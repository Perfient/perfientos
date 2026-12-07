"""
User Management Router for Perfient Core.
Enables administrators to view, create, delete, and manage OS accounts
with isolated system spaces and PAM authentication.
"""
import logging
import os
import re
import shutil
import subprocess
import time
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

import server
from core.config import HOST_ROOT

router = APIRouter(prefix="/api/users", tags=["users"])
logger = logging.getLogger(__name__)


class UserCreateRequest(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=8, max_length=128)


class UserDeleteRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)


class UserPasswordUpdateRequest(BaseModel):
    password: str = Field(min_length=8, max_length=128)


class UserUsernameUpdateRequest(BaseModel):
    new_username: str = Field(min_length=3, max_length=32)


def _get_admin_users() -> set[str]:
    """Return all usernames with administrative access to manage accounts."""
    admins = {"root", "admin"}
    try:
        with server._connect_auth_db() as conn:
            # First registered box user acts as appliance owner/admin
            row = conn.execute("SELECT username FROM box_users ORDER BY created_at ASC LIMIT 1").fetchone()
            if row and row["username"]:
                admins.add(row["username"])
            # If at most 1 box user exists, they are always admin
            count = conn.execute("SELECT COUNT(*) AS c FROM box_users").fetchone()
            if count and count["c"] <= 1:
                all_users = conn.execute("SELECT username FROM box_users").fetchall()
                for u in all_users:
                    admins.add(u["username"])
    except Exception:
        pass
    return admins


def _require_admin_privileges(request: Request) -> str:
    """Enforces that only an authenticated admin/owner can manage OS accounts."""
    token = request.cookies.get("perfient_session")
    if not token:
        auth_header = request.headers.get("authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
    username = server._user_from_token(token)
    if not username:
        raise HTTPException(status_code=401, detail="Authentication required.")

    admins = _get_admin_users()
    if username not in admins:
        raise HTTPException(status_code=403, detail="Administrative privileges required to manage accounts.")
    return username


def _get_all_os_users() -> list[str]:
    """Return all valid interactive login user accounts (excluding root) from host or container /etc/passwd."""
    users = []
    if HOST_ROOT and HOST_ROOT != "/" and os.path.isdir(os.path.join(HOST_ROOT, "etc")):
        passwd_paths = [os.path.join(HOST_ROOT, "etc", "passwd")]
    else:
        passwd_paths = ["/etc/passwd"]

    for passwd_path in passwd_paths:
        try:
            if os.path.isfile(passwd_path):
                with open(passwd_path, "r", encoding="utf-8") as handle:
                    for line in handle:
                        parts = line.strip().split(":")
                        if len(parts) >= 7:
                            name, _, uid, _, _, _, shell = parts[:7]
                            try:
                                if int(uid) >= 1000 and name != "root" and not shell.endswith(("nologin", "false")):
                                    if name not in users:
                                        users.append(name)
                            except ValueError:
                                continue
                if users:
                    return users
        except Exception:
            pass
    return [u for u in server._existing_os_users() if u != "root"]


PROTECTED_SYSTEM_USERS = {
    "root", "daemon", "bin", "sys", "sync",
    "games", "man", "lp", "mail", "news", "uucp", "proxy", "www-data",
    "backup", "list", "irc", "gnats", "nobody", "systemd-network",
    "systemd-resolve", "systemd-timesync", "messagebus", "sshd", "_apt",
    "syslog", "uuidd", "tcpdump", "tss",
}


def _os_user_exists_host_only(username: str) -> bool:
    """Check whether a user account exists on the host system without consulting stale container bind mounts."""
    if HOST_ROOT and HOST_ROOT != "/":
        host_passwd = os.path.join(HOST_ROOT, "etc", "passwd")
        if os.path.isfile(host_passwd):
            try:
                with open(host_passwd, "r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if line.startswith(f"{username}:"):
                            return True
            except OSError:
                pass
            return False
        if os.path.isdir(HOST_ROOT):
            try:
                res = subprocess.run(["chroot", HOST_ROOT, "id", "-u", username], capture_output=True, text=True)
                return res.returncode == 0
            except Exception:
                pass
            return False

    if os.name == "nt":
        return False

    if os.path.isfile("/etc/passwd"):
        try:
            with open("/etc/passwd", "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line.startswith(f"{username}:"):
                        return True
        except OSError:
            pass

    try:
        res = subprocess.run(["id", "-u", username], capture_output=True, text=True)
        return res.returncode == 0
    except Exception:
        return False


def _check_user_exists(username: str) -> bool:
    """Check whether an active registered box user or host OS user exists."""
    try:
        with server._connect_auth_db() as conn:
            row = conn.execute("SELECT 1 FROM box_users WHERE username = ?", (username,)).fetchone()
            if row:
                return True
    except Exception:
        pass

    return _os_user_exists_host_only(username)


@router.get("")
def list_users(request: Request):
    """List all accounts registered on this box with role, status, and metadata."""
    token = request.cookies.get("perfient_session", "")
    current_user = server._user_from_token(token)
    admins = _get_admin_users()
    is_admin = bool(current_user and current_user in admins)

    user_rows = []
    try:
        with server._connect_auth_db() as conn:
            # Always ensure root is not stored in box_users
            conn.execute("DELETE FROM box_users WHERE username = 'root'")
            rows = conn.execute("SELECT username, created_at FROM box_users WHERE username != 'root' ORDER BY created_at ASC").fetchall()
            for r in rows:
                u_name = r["username"]
                user_rows.append({
                    "username": u_name,
                    "created_at": r["created_at"],
                    "is_admin": u_name in admins,
                    "is_owner": len(user_rows) == 0,
                    "is_current": u_name == current_user,
                })
    except Exception as exc:
        logger.warning(f"Error querying box_users table: {exc}")

    # Fallback to existing OS users if box_users table is empty
    if not user_rows:
        existing = [u for u in _get_all_os_users() if u != "root"]
        for idx, u_name in enumerate(existing):
            user_rows.append({
                "username": u_name,
                "created_at": time.time(),
                "is_admin": u_name in admins or idx == 0,
                "is_owner": idx == 0,
                "is_current": u_name == current_user,
            })

    # Only admin can see all users. Other users should only see their own account.
    if not is_admin:
        user_rows = [u for u in user_rows if u["username"] == current_user]
        if current_user and not user_rows:
            user_rows.append({
                "username": current_user,
                "created_at": time.time(),
                "is_admin": False,
                "is_owner": False,
                "is_current": True,
            })

    return {
        "users": user_rows,
        "current_user": current_user,
        "is_admin": is_admin,
    }


def _run_via_docker_socket(cmd: list[str], input_text: str = None) -> tuple[bool, str]:
    """Execute host-modifying commands through Docker daemon mounting host root as rw."""
    socket_path = "/var/run/docker.sock"
    if not os.path.exists(socket_path):
        return False, "Docker socket unavailable"

    try:
        import docker
        client = docker.from_env(timeout=25)
    except Exception as exc:
        return False, f"Could not connect to Docker daemon: {exc}"

    try:
        image_name = None
        container_id = os.environ.get("HOSTNAME")
        if container_id:
            try:
                curr = client.containers.get(container_id)
                image_name = curr.image.id
            except Exception:
                pass

        if not image_name:
            candidates = [
                os.environ.get("CODE_RUNNER_IMAGE", "perfient-code-runner:local"),
                "perfient-stack-perfient-core-os",
                "perfient_core_os",
                "python:3.12-slim",
                "ubuntu:latest",
                "debian:latest",
            ]
            for candidate in candidates:
                try:
                    client.images.get(candidate)
                    image_name = candidate
                    break
                except Exception:
                    continue

        if not image_name:
            try:
                imgs = client.images.list()
                if imgs:
                    image_name = imgs[0].id
            except Exception:
                pass

        if not image_name:
            return False, "No usable container image found to execute host user operation"

        import shlex
        if input_text:
            escaped_input = shlex.quote(input_text.strip())
            cmd_str = " ".join(shlex.quote(c) for c in cmd)
            shell_script = f"printf '%s\\n' {escaped_input} | chroot /host {cmd_str}"
            command_to_run = ["sh", "-c", shell_script]
        else:
            command_to_run = ["chroot", "/host"] + cmd

        res = client.containers.run(
            image=image_name,
            command=command_to_run,
            volumes={"/": {"bind": "/host", "mode": "rw"}},
            user="0:0",
            privileged=True,
            remove=True,
            network_mode="none",
        )
        output = res.decode("utf-8", errors="replace") if isinstance(res, bytes) else str(res or "")
        return True, output
    except Exception as exc:
        err = getattr(exc, "stderr", None)
        if isinstance(err, bytes):
            err = err.decode("utf-8", errors="replace")
        return False, str(err or exc)
    finally:
        try:
            client.close()
        except Exception:
            pass


def _update_shadow_password_direct(username: str, password_hash: str) -> bool:
    """Directly, safely, and atomically update the user's password hash in all available /etc/shadow locations.
    
    Handles Docker bind mounts gracefully: if os.replace fails with EBUSY (due to /etc/shadow
    being a bind-mounted single file inode), it writes directly in-place to preserve the inode
    and maintain synchronization across host and container.
    """
    if HOST_ROOT and HOST_ROOT != "/" and os.path.isdir(os.path.join(HOST_ROOT, "etc")):
        shadow_paths = [os.path.join(HOST_ROOT, "etc", "shadow")]
    else:
        shadow_paths = ["/etc/shadow"]

    # De-duplicate paths while preserving order
    seen_paths = set()
    unique_paths = []
    for sp in shadow_paths:
        norm = os.path.normpath(sp)
        if norm not in seen_paths:
            seen_paths.add(norm)
            unique_paths.append(sp)

    updated_any = False
    days_since_epoch = int(time.time() / 86400)

    for shadow_path in unique_paths:
        try:
            if not os.path.isfile(shadow_path):
                continue
            with open(shadow_path, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
            new_lines = []
            found = False
            for line in lines:
                parts = line.strip().split(":")
                if len(parts) >= 2 and parts[0] == username:
                    parts[1] = password_hash
                    if len(parts) > 2:
                        parts[2] = str(days_since_epoch)
                    new_lines.append(":".join(parts) + "\n")
                    found = True
                else:
                    new_lines.append(line)
            if found:
                dir_name = os.path.dirname(shadow_path)
                stat_info = os.stat(shadow_path)
                tmp_path = os.path.join(dir_name, f".shadow_tmp_{os.getpid()}_{time.time_ns()}")
                with open(tmp_path, "w", encoding="utf-8") as tmp:
                    tmp.writelines(new_lines)
                os.chmod(tmp_path, stat_info.st_mode)
                try:
                    os.chown(tmp_path, stat_info.st_uid, stat_info.st_gid)
                except Exception:
                    pass

                replaced = False
                try:
                    os.replace(tmp_path, shadow_path)
                    replaced = True
                except OSError:
                    # In Docker, single-file bind mounts (/etc/shadow) raise EBUSY (Errno 16) on os.replace.
                    # Fall back to in-place write to modify the bind-mounted file directly.
                    try:
                        with open(shadow_path, "w", encoding="utf-8") as f:
                            f.writelines(new_lines)
                        replaced = True
                    except Exception as write_err:
                        logger.warning(f"In-place shadow write failed for {shadow_path}: {write_err}")
                finally:
                    if os.path.exists(tmp_path):
                        try:
                            os.unlink(tmp_path)
                        except Exception:
                            pass

                if replaced:
                    updated_any = True
                    logger.info(f"Updated shadow password entry for {username} in {shadow_path}")
        except Exception as exc:
            logger.warning(f"Direct shadow update failed on {shadow_path}: {exc}")

    return updated_any


def _remove_os_user_from_files(username: str) -> bool:
    """Directly remove user entries from /etc/passwd, /etc/shadow, /etc/group, /etc/gshadow
    across host and container configurations, handling Docker bind mounts safely.
    """
    target_files = ["passwd", "shadow", "group", "gshadow"]
    if HOST_ROOT and HOST_ROOT != "/" and os.path.isdir(os.path.join(HOST_ROOT, "etc")):
        base_dirs = [os.path.join(HOST_ROOT, "etc")]
    else:
        base_dirs = ["/etc"]

    purged_any = False
    for bdir in base_dirs:
        for fname in target_files:
            fpath = os.path.join(bdir, fname)
            if not os.path.isfile(fpath):
                continue
            try:
                with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()
                new_lines = []
                changed = False
                for line in lines:
                    parts = line.strip().split(":")
                    if parts and parts[0] == username:
                        changed = True
                        continue
                    if fname in ("group", "gshadow") and len(parts) >= 4 and parts[3]:
                        members = [m.strip() for m in parts[3].split(",") if m.strip() != username]
                        if len(members) != len([m.strip() for m in parts[3].split(",") if m.strip()]):
                            changed = True
                            parts[3] = ",".join(members)
                            line = ":".join(parts) + "\n"
                    new_lines.append(line)
                if changed:
                    dir_name = os.path.dirname(fpath)
                    stat_info = os.stat(fpath)
                    tmp_path = os.path.join(dir_name, f".tmp_{fname}_{os.getpid()}_{time.time_ns()}")
                    with open(tmp_path, "w", encoding="utf-8") as tmp:
                        tmp.writelines(new_lines)
                    os.chmod(tmp_path, stat_info.st_mode)
                    try:
                        os.chown(tmp_path, stat_info.st_uid, stat_info.st_gid)
                    except Exception:
                        pass
                    try:
                        os.replace(tmp_path, fpath)
                        purged_any = True
                    except OSError:
                        try:
                            with open(fpath, "w", encoding="utf-8") as f:
                                f.writelines(new_lines)
                            purged_any = True
                        except Exception as write_err:
                            logger.warning(f"In-place purge failed for {fpath}: {write_err}")
                    finally:
                        if os.path.exists(tmp_path):
                            try:
                                os.unlink(tmp_path)
                            except Exception:
                                pass
            except Exception as exc:
                logger.warning(f"Could not purge {username} from {fpath}: {exc}")

    return purged_any


def _rename_os_user_in_files(old_username: str, new_username: str) -> bool:
    """Safely replace occurrences of old_username with new_username across
    /etc/passwd, /etc/shadow, /etc/group, /etc/gshadow in host and container.
    """
    target_files = ["passwd", "shadow", "group", "gshadow"]
    if HOST_ROOT and HOST_ROOT != "/" and os.path.isdir(os.path.join(HOST_ROOT, "etc")):
        base_dirs = [os.path.join(HOST_ROOT, "etc")]
    else:
        base_dirs = ["/etc"]

    renamed_any = False
    for bdir in base_dirs:
        for fname in target_files:
            fpath = os.path.join(bdir, fname)
            if not os.path.isfile(fpath):
                continue
            try:
                with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()
                new_lines = []
                changed = False
                for line in lines:
                    parts = line.strip().split(":")
                    if not parts or not parts[0]:
                        new_lines.append(line)
                        continue

                    # 1. User/group definition line
                    if parts[0] == old_username:
                        changed = True
                        parts[0] = new_username
                        # In passwd: check home directory part (index 5)
                        if fname == "passwd" and len(parts) >= 6:
                            if parts[5] == f"/home/{old_username}":
                                parts[5] = f"/home/{new_username}"
                        line = ":".join(parts) + "\n"

                    # 2. Group membership list (index 3 in group/gshadow)
                    elif fname in ("group", "gshadow") and len(parts) >= 4 and parts[3]:
                        members = [m.strip() for m in parts[3].split(",") if m.strip()]
                        if old_username in members:
                            changed = True
                            members = [new_username if m == old_username else m for m in members]
                            parts[3] = ",".join(members)
                            line = ":".join(parts) + "\n"

                    new_lines.append(line)

                if changed:
                    dir_name = os.path.dirname(fpath)
                    stat_info = os.stat(fpath)
                    tmp_path = os.path.join(dir_name, f".tmp_ren_{fname}_{os.getpid()}_{time.time_ns()}")
                    with open(tmp_path, "w", encoding="utf-8") as tmp:
                        tmp.writelines(new_lines)
                    os.chmod(tmp_path, stat_info.st_mode)
                    try:
                        os.chown(tmp_path, stat_info.st_uid, stat_info.st_gid)
                    except Exception:
                        pass
                    try:
                        os.replace(tmp_path, fpath)
                        renamed_any = True
                    except OSError:
                        try:
                            with open(fpath, "w", encoding="utf-8") as f:
                                f.writelines(new_lines)
                            renamed_any = True
                        except Exception as write_err:
                            logger.warning(f"In-place rename failed for {fpath}: {write_err}")
                    finally:
                        if os.path.exists(tmp_path):
                            try:
                                os.unlink(tmp_path)
                            except Exception:
                                pass
            except Exception as exc:
                logger.warning(f"Could not rename {old_username} in {fpath}: {exc}")

    return renamed_any


def _run_system_cmd(cmd: list[str], input_text: str = None) -> tuple[bool, str]:
    """Execute system command on the host with resilient fallback cascade:
    1. chroot HOST_ROOT if HOST_ROOT/etc is writable
    2. Docker socket execution mounting host / as /host:rw
    3. Direct container execution (bare-metal or rootfs writable)
    4. Windows development simulation
    """
    errors = []

    # 1. If HOST_ROOT is mounted read-write
    if os.path.isdir(HOST_ROOT) and HOST_ROOT != "/":
        etc_dir = os.path.join(HOST_ROOT, "etc")
        if os.path.isdir(etc_dir) and os.access(etc_dir, os.W_OK):
            try:
                chroot_cmd = ["chroot", HOST_ROOT] + cmd
                res = subprocess.run(chroot_cmd, input=input_text, check=True, capture_output=True, text=True, timeout=10)
                return True, res.stdout or ""
            except subprocess.TimeoutExpired:
                errors.append(f"chroot ({HOST_ROOT}): timed out after 10s")
            except Exception as exc:
                err = (exc.stderr or str(exc)).strip() if isinstance(exc, subprocess.CalledProcessError) else str(exc)
                errors.append(f"chroot ({HOST_ROOT}): {err}")

    # 2. If running inside Docker and /var/run/docker.sock is available, run via ephemeral container with /host:rw
    if os.path.exists("/var/run/docker.sock"):
        ok, docker_out = _run_via_docker_socket(cmd, input_text)
        if ok:
            return True, docker_out
        errors.append(f"docker.sock: {docker_out}")

    # 3. Direct execution in container/host
    try:
        res = subprocess.run(cmd, input=input_text, check=True, capture_output=True, text=True, timeout=10)
        return True, res.stdout or ""
    except subprocess.TimeoutExpired:
        errors.append("direct: timed out after 10s")
    except Exception as exc:
        err = (exc.stderr or str(exc)).strip() if isinstance(exc, subprocess.CalledProcessError) else str(exc)
        errors.append(f"direct: {err}")

    # 4. If on Windows / dev environment, simulate cleanly
    if os.name == 'nt':
        logger.info(f"Windows development environment: simulated {' '.join(cmd)}")
        return True, "Simulated on Windows"

    return False, " | ".join(errors)


def _purge_stale_os_user(username: str):
    """Forcefully purge any leftover / orphaned OS user records, groups, and home directories
    for a user that is no longer an active registered account in box_users.
    """
    logger.info(f"Purging stale leftover OS user records for '{username}'")
    _run_system_cmd(["userdel", "-f", "-r", username])
    _run_system_cmd(["groupdel", username])
    _remove_os_user_from_files(username)
    for home_base in ["/home", f"{HOST_ROOT}/home"]:
        u_home = os.path.join(home_base, username)
        if os.path.exists(u_home):
            try:
                shutil.rmtree(u_home, ignore_errors=True)
            except Exception:
                pass
    with server._connect_auth_db() as conn:
        conn.execute("DELETE FROM sessions WHERE username = ?", (username,))
        conn.execute("DELETE FROM app_launch_tickets WHERE username = ?", (username,))
        conn.execute("DELETE FROM app_access_tokens WHERE username = ?", (username,))


@router.post("", status_code=201)
@router.post("/create", status_code=201)
def create_user(req: UserCreateRequest, admin: str = Depends(_require_admin_privileges)):
    """Creates a new native OS user with home directory and PAM password."""
    username = req.username.strip().lower()

    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", username) or len(username) < 3:
        raise HTTPException(
            status_code=400,
            detail="Username must be 3-32 characters, start with a letter or underscore, and contain only lowercase letters, digits, '_' or '-'.",
        )

    if username in PROTECTED_SYSTEM_USERS:
        raise HTTPException(status_code=400, detail=f'"{username}" is a reserved system account.')

    # Check if an active account already exists in box_users
    with server._connect_auth_db() as conn:
        existing_active = conn.execute("SELECT 1 FROM box_users WHERE LOWER(username) = LOWER(?)", (username,)).fetchone()
        if existing_active:
            if os.name != 'nt' and not _os_user_exists_host_only(username):
                # Stale database record without corresponding OS user - purge it
                conn.execute("DELETE FROM box_users WHERE LOWER(username) = LOWER(?)", (username,))
                conn.commit()
            else:
                raise HTTPException(status_code=409, detail=f'User account "{username}" already exists.')

    # If an orphaned / previously deleted OS user entry exists on host, purge it cleanly before creation
    if _os_user_exists_host_only(username):
        _purge_stale_os_user(username)

    # 1. Execute unprivileged useradd with standard home folder and bash shell
    hash_val = server._generate_password_hash(req.password)
    useradd_cmd = ["useradd", "-m", "-s", "/bin/bash"]
    if hash_val:
        useradd_cmd.extend(["-p", hash_val])
    useradd_cmd.append(username)

    ok, err = _run_system_cmd(useradd_cmd)
    if not ok:
        raise HTTPException(status_code=500, detail=f"OS useradd failed: {err}")

    # 2. If password wasn't set atomically via -p, set via chpasswd
    if not hash_val:
        ok, err = _run_system_cmd(["chpasswd"], input_text=f"{username}:{req.password}\n")
        if not ok:
            # Rollback user creation
            _run_system_cmd(["userdel", "-r", username])
            raise HTTPException(status_code=500, detail=f"Setting user password failed: {err}")

    # 3. Synchronize to auth database
    with server._connect_auth_db() as conn:
        conn.execute(
            "INSERT INTO box_users (username, created_at) VALUES (?, ?)",
            (username, time.time())
        )

    logger.info(f"Admin {admin} created new user account: {username}")
    return {
        "status": "success",
        "message": f'User account "{username}" created successfully.',
        "created_os_user": username,
    }


@router.delete("/{username}")
def delete_user_by_path(username: str, admin: str = Depends(_require_admin_privileges)):
    """Deletes an OS user and purges their data and active sessions."""
    return _delete_user_core(username, admin)


@router.delete("/delete")
def execute_native_os_user_deletion(req: UserDeleteRequest, admin: str = Depends(_require_admin_privileges)):
    """Delete endpoint accepting UserDeleteRequest body for backward compatibility."""
    return _delete_user_core(req.username, admin)


def _delete_user_core(username: str, admin: str):
    username = username.strip().lower()

    if username in {"root", admin}:
        raise HTTPException(status_code=400, detail="Protected administrative accounts cannot be deleted.")

    admins = _get_admin_users()
    if username in admins:
        with server._connect_auth_db() as conn:
            first_user = conn.execute("SELECT username FROM box_users ORDER BY created_at ASC LIMIT 1").fetchone()
            if first_user and first_user["username"] == username:
                raise HTTPException(status_code=400, detail="Primary box owner account cannot be deleted.")

    # 1. Force remove OS user and wipe home folder via userdel
    ok, err = _run_system_cmd(["userdel", "-f", "-r", username])
    if not ok:
        logger.warning(f"OS userdel warning for {username}: {err}")

    # 2. Clean up user's primary group if leftover
    _run_system_cmd(["groupdel", username])

    # 3. Clean up user from passwd/shadow/group files directly
    _remove_os_user_from_files(username)

    # 4. Clean up any leftover home directories
    for home_base in ["/home", f"{HOST_ROOT}/home"]:
        u_home = os.path.join(home_base, username)
        if os.path.exists(u_home):
            try:
                shutil.rmtree(u_home, ignore_errors=True)
            except Exception:
                pass

    # 5. Wipe active sessions, tickets, tokens, and box_users record
    with server._connect_auth_db() as conn:
        conn.execute("DELETE FROM box_users WHERE LOWER(username) = LOWER(?)", (username,))
        conn.execute("DELETE FROM sessions WHERE LOWER(username) = LOWER(?)", (username,))
        conn.execute("DELETE FROM app_launch_tickets WHERE LOWER(username) = LOWER(?)", (username,))
        conn.execute("DELETE FROM app_access_tokens WHERE LOWER(username) = LOWER(?)", (username,))

    logger.info(f"Admin {admin} deleted user account: {username}")
    return {
        "status": "success",
        "message": f'User account "{username}" has been removed.',
        "deleted_os_user": username,
    }


@router.post("/{username}/password")
def update_user_password(username: str, req: UserPasswordUpdateRequest, request: Request):
    """Allows an administrator to reset a user's password, or a user to update their own."""
    token = request.cookies.get("perfient_session", "")
    current_user = server._user_from_token(token)
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required.")

    username = username.strip().lower()
    admins = _get_admin_users()

    # User can change their own password, or admin can change any password
    if current_user != username and current_user not in admins:
        raise HTTPException(status_code=403, detail="Permission denied to change this user's password.")

    if not _check_user_exists(username):
        if os.name != 'nt':
            raise HTTPException(status_code=404, detail="User account not found.")

    hash_val = server._generate_password_hash(req.password)
    ok_direct = False
    ok_cmd = False
    err = ""

    # 1. Update shadow files directly in container and host (with in-place fallback for bind mounts)
    if hash_val:
        ok_direct = _update_shadow_password_direct(username, hash_val)

    # 2. Also execute host system command (chpasswd / usermod) to ensure host PAM/shadow subsystem is in sync
    ok_cmd, err = _run_system_cmd(["chpasswd"], input_text=f"{username}:{req.password}\n")
    if not ok_cmd and hash_val:
        ok_cmd, err = _run_system_cmd(["usermod", "-p", hash_val, username])

    # 3. If direct update succeeded or system command succeeded, re-sync shadow files if needed
    if ok_cmd and not ok_direct:
        # Host updated shadow; re-read host hash and sync to container shadow if needed
        host_hash = server._get_shadow_hash(username)
        if host_hash:
            _update_shadow_password_direct(username, host_hash)
            ok_direct = True
    elif ok_direct and not ok_cmd and hash_val:
        # Direct shadow update succeeded on both host and container mounts
        pass

    if not ok_direct and not ok_cmd:
        if os.name == 'nt':
            ok_direct = True
        else:
            raise HTTPException(status_code=500, detail=f"Password update failed: {err}")

    # Invalidate other existing sessions for that user
    with server._connect_auth_db() as conn:
        conn.execute("DELETE FROM sessions WHERE username = ? AND token != ?", (username, token))

    logger.info(f"Password updated for user: {username} by {current_user}")
    return {
        "status": "success",
        "message": f'Password for "{username}" updated successfully.',
        "username": username,
    }


@router.post("/{username}/username")
@router.put("/{username}/username")
def update_user_username(username: str, req: UserUsernameUpdateRequest, request: Request):
    """Allows an administrator or the account owner to update the account username."""
    token = request.cookies.get("perfient_session", "")
    if not token:
        auth_header = request.headers.get("authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
    current_user = server._user_from_token(token)
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required.")

    old_username = username.strip().lower()
    new_username = req.new_username.strip().lower()

    admins = _get_admin_users()
    if current_user != old_username and current_user not in admins:
        raise HTTPException(status_code=403, detail="Permission denied to modify this user account.")

    if old_username == "root":
        raise HTTPException(status_code=400, detail="Protected system accounts cannot be renamed.")

    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", new_username) or len(new_username) < 3:
        raise HTTPException(
            status_code=400,
            detail="Username must be 3-32 characters, start with a letter or underscore, and contain only lowercase letters, digits, '_' or '-'.",
        )

    if old_username == new_username:
        return {
            "status": "success",
            "message": "Username unchanged.",
            "old_username": old_username,
            "new_username": new_username,
        }

    if new_username in PROTECTED_SYSTEM_USERS:
        raise HTTPException(status_code=400, detail=f'"{new_username}" is a reserved system account.')

    # Check if another active box user currently has this username
    with server._connect_auth_db() as conn:
        existing_active = conn.execute("SELECT 1 FROM box_users WHERE LOWER(username) = LOWER(?)", (new_username,)).fetchone()
        if existing_active:
            if os.name != 'nt' and not _os_user_exists_host_only(new_username):
                # Stale database record without corresponding OS user - purge it
                conn.execute("DELETE FROM box_users WHERE LOWER(username) = LOWER(?)", (new_username,))
                conn.commit()
            else:
                raise HTTPException(status_code=409, detail=f'User account "{new_username}" already exists.')

    if not _check_user_exists(old_username) and os.name != 'nt':
        raise HTTPException(status_code=404, detail=f'User account "{old_username}" does not exist.')

    # If new_username has stale/orphaned OS remnants from a previously deleted user, purge them
    if _os_user_exists_host_only(new_username):
        _purge_stale_os_user(new_username)

    # 1. Run usermod to update login name and move home folder
    cmd = ["usermod", "-l", new_username, "-d", f"/home/{new_username}", "-m", old_username]
    ok, err = _run_system_cmd(cmd)
    if not ok:
        ok, err = _run_system_cmd(["usermod", "-l", new_username, old_username])
        if not ok and os.name != 'nt':
            logger.warning(f"usermod failed for {old_username} -> {new_username}: {err}")

    # 2. Rename primary group if it matches old_username
    _run_system_cmd(["groupmod", "-n", new_username, old_username])

    # 3. Safely update passwd / shadow / group / gshadow files directly across mounts
    _rename_os_user_in_files(old_username, new_username)

    # 4. Cleanly rename home directory without creating duplicate directories or symlinks
    for home_base in ["/home", f"{HOST_ROOT}/home"]:
        if not os.path.isdir(home_base):
            continue
        old_home = os.path.join(home_base, old_username)
        new_home = os.path.join(home_base, new_username)

        # Remove any leftover symlinks from earlier renames so they do not conflict or cause nesting
        for target in [new_home, old_home]:
            if os.path.islink(target):
                try:
                    os.unlink(target)
                except Exception as exc:
                    logger.warning(f"Could not unlink symlink {target}: {exc}")

        # If old_home exists and new_home does not, rename it cleanly
        if os.path.exists(old_home) and not os.path.exists(new_home):
            try:
                os.rename(old_home, new_home)
            except Exception:
                try:
                    shutil.move(old_home, new_home)
                except Exception as exc:
                    logger.warning(f"Could not move {old_home} to {new_home}: {exc}")

        # Clean up any accidental nested symlink created inside the home folder
        active_home = new_home if os.path.exists(new_home) else old_home
        if os.path.isdir(active_home):
            for candidate in [old_username, new_username]:
                nested_link = os.path.join(active_home, candidate)
                if os.path.islink(nested_link):
                    try:
                        os.unlink(nested_link)
                    except Exception:
                        pass

        # Update ownership of the new home directory to new_username
        _run_system_cmd(["chown", "-R", f"{new_username}:{new_username}", f"/home/{new_username}"])

    # 5. Synchronize database tables (box_users, sessions, app_launch_tickets, app_access_tokens)
    with server._connect_auth_db() as conn:
        conn.execute("UPDATE box_users SET username = ? WHERE LOWER(username) = LOWER(?)", (new_username, old_username))
        conn.execute("UPDATE sessions SET username = ? WHERE LOWER(username) = LOWER(?)", (new_username, old_username))
        conn.execute("UPDATE app_launch_tickets SET username = ? WHERE LOWER(username) = LOWER(?)", (new_username, old_username))
        conn.execute("UPDATE app_access_tokens SET username = ? WHERE LOWER(username) = LOWER(?)", (new_username, old_username))

    logger.info(f"User '{old_username}' renamed to '{new_username}' by '{current_user}'")
    return {
        "status": "success",
        "message": f'Username updated to "{new_username}" successfully.',
        "old_username": old_username,
        "new_username": new_username,
    }
