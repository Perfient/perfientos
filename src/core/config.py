"""
Configuration, environment variables, paths, and defaults for Perfient Core.
"""
import os
import re
import sys
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

DATA_DIR = os.environ.get("DATA_DIR", "/data")
CODE_RUNNER_IMAGE = os.environ.get("CODE_RUNNER_IMAGE", "perfient-code-runner:local")
CODE_STORAGE_HOST_PATH = os.environ.get("CODE_STORAGE_HOST_PATH", "")
HOST_ROOT = "/host-root" if os.path.exists("/host-root") else "/"
IMAGE_API_URL = os.environ.get("IMAGE_API_URL", "").strip()
IMAGE_EDIT_API_URL = os.environ.get("IMAGE_EDIT_API_URL", "").strip()
IMAGE_MODEL = (
    os.environ.get("IMAGE_MODEL", "").strip()
    or os.environ.get("LEMONADE_IMAGE_MODEL", "").strip()
    or "FLUX.1-schnell"
)
# Backwards-compatible aliases preserved for external callers/legacy env files
LEMONADE_IMAGE_URL = IMAGE_API_URL or os.environ.get(
    "LEMONADE_IMAGE_URL", "http://lemonade:13305/v1/images/generations"
).strip()
LEMONADE_IMAGE_EDIT_URL = IMAGE_EDIT_API_URL or os.environ.get(
    "LEMONADE_IMAGE_EDIT_URL", "http://lemonade:13305/v1/images/edits"
).strip()
def normalize_agent_runtime(raw: str | None) -> str:
    """Normalize legacy `native` / blank AGENT_RUNTIME values to `perfient`."""
    cleaned = (raw or "").strip().lower()
    if cleaned in ("", "native"):
        return "perfient"
    return cleaned


LEMONADE_IMAGE_MODEL = IMAGE_MODEL
AGENT_RUNTIME = normalize_agent_runtime(os.environ.get("AGENT_RUNTIME", "perfient"))
AGENT_BASE_URL = os.environ.get("AGENT_BASE_URL", "").strip().rstrip("/")
AGENT_API_KEY = os.environ.get("AGENT_API_KEY", "").strip()
HERMES_CHAT_URL = os.environ.get("HERMES_CHAT_URL", "http://hermes:8642/v1/chat/completions")
HERMES_API_KEY = os.environ.get("HERMES_API_KEY", "").strip()
GAIA_CHAT_URL = os.environ.get("GAIA_CHAT_URL", "http://gaia:8080/v1/chat/completions")
GAIA_API_KEY = os.environ.get("GAIA_API_KEY", "")
GAIA_AGENT_MODEL = os.environ.get("GAIA_AGENT_MODEL", "gaia")
INFERENCE_ENGINE = os.environ.get("INFERENCE_ENGINE", "auto").strip().lower() or "auto"
INFERENCE_BASE_URL = os.environ.get("INFERENCE_BASE_URL", "").strip().rstrip("/")
LLAMA_CPP_URL = os.environ.get("LLAMA_CPP_URL", "http://llama-cpp:8080/v1/chat/completions")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://ollama:11434/v1/chat/completions")
VLLM_URL = os.environ.get("VLLM_URL", "http://vllm:8000/v1/chat/completions")
LEMONADE_CHAT_URL = os.environ.get("LEMONADE_CHAT_URL", "http://lemonade:13305/v1/chat/completions")


def _extract_v1_origin(url: str) -> str:
    """Return the OpenAI-compatible server origin before `/v1`."""
    cleaned = (url or "").strip().rstrip("/")
    if not cleaned:
        return ""
    if "/v1/" in cleaned:
        return cleaned.split("/v1/", 1)[0].rstrip("/")
    if cleaned.endswith("/v1"):
        return cleaned[:-3].rstrip("/")
    return cleaned


def resolve_image_endpoints() -> tuple[str, str]:
    """Resolve OpenAI-compatible image generation and edit endpoints for any engine."""
    explicit_gen = os.environ.get("IMAGE_API_URL", "").strip()
    explicit_edit = os.environ.get("IMAGE_EDIT_API_URL", "").strip()
    legacy_gen = os.environ.get("LEMONADE_IMAGE_URL", "").strip()
    legacy_edit = os.environ.get("LEMONADE_IMAGE_EDIT_URL", "").strip()

    base_override = _extract_v1_origin(os.environ.get("INFERENCE_BASE_URL", "") or INFERENCE_BASE_URL)
    engine = (os.environ.get("INFERENCE_ENGINE", "") or INFERENCE_ENGINE or "auto").strip().lower()
    engine_chat_urls = {
        "llama-cpp": os.environ.get("LLAMA_CPP_URL", "") or LLAMA_CPP_URL,
        "llamacpp": os.environ.get("LLAMA_CPP_URL", "") or LLAMA_CPP_URL,
        "llama_cpp": os.environ.get("LLAMA_CPP_URL", "") or LLAMA_CPP_URL,
        "ollama": os.environ.get("OLLAMA_URL", "") or OLLAMA_URL,
        "vllm": os.environ.get("VLLM_URL", "") or VLLM_URL,
        "lemonade": os.environ.get("LEMONADE_CHAT_URL", "") or LEMONADE_CHAT_URL,
    }
    engine_origin = _extract_v1_origin(engine_chat_urls.get(engine, os.environ.get("LEMONADE_CHAT_URL", "") or LEMONADE_CHAT_URL))
    inferred_origin = base_override or engine_origin or "http://lemonade:13305"

    gen_url = explicit_gen or legacy_gen or f"{inferred_origin}/v1/images/generations"
    gen_origin = _extract_v1_origin(explicit_gen or legacy_gen) if (explicit_gen or legacy_gen) else inferred_origin
    edit_url = explicit_edit or legacy_edit or f"{gen_origin}/v1/images/edits"
    return gen_url, edit_url
LEMONADE_API_KEY = os.environ.get("LEMONADE_API_KEY", "")
LOCAL_ROUTER_MODEL = os.environ.get("LOCAL_ROUTER_MODEL", "user.my-local-agent-router")
CHAT_MODEL_NAME = os.environ.get("CHAT_MODEL_NAME", "Qwen2.5-VL-7B-Instruct-GGUF")
QWEN_VL_MODEL = os.environ.get("QWEN_VL_MODEL", "Qwen2.5-VL-7B-Instruct-GGUF")
QWEN_CODER_MODEL = os.environ.get("QWEN_CODER_MODEL", "Qwen2.5-Coder-7B-Instruct-GGUF")
GEMMA_LOGIC_MODEL = os.environ.get("GEMMA_LOGIC_MODEL", "Gemma-4-E4B-it-GGUF")
EMBEDDING_MODEL_NAME = os.environ.get("EMBEDDING_MODEL_NAME", "nomic-embed-text-v1.5-GGUF")
CHAT_DB_PATH = os.environ.get("CHAT_DB_PATH", "/data/.perfient/chats.sqlite3")
BILLING_DB_PATH = os.environ.get("BILLING_DB_PATH", "/data/.perfient/billing.sqlite3")
SETTINGS_PATH = os.environ.get("SETTINGS_PATH", "/data/.perfient/settings.json")
MAX_UPLOAD_BYTES = 1024 * 1024 * 1024
def _resolve_repo_data_dir() -> Path:
    env_root = os.environ.get("PERFIENT_DATA_ROOT") or os.environ.get("EXTENSION_DATA_DIR")
    if env_root:
        return Path(env_root)
    docker_mount = Path("/opt/perfient/data")
    if docker_mount.is_dir():
        return docker_mount
    repo_data = Path(__file__).resolve().parent.parent.parent / "data"
    try:
        data_dir_resolved = Path(DATA_DIR).resolve()
    except Exception:
        data_dir_resolved = Path("/data")
    # Guard against Docker `/app/core/config.py` resolving parent.parent.parent / "data" == `/data` (8TB archive).
    if repo_data.is_dir() and repo_data.resolve() != Path("/data") and repo_data.resolve() != data_dir_resolved:
        return repo_data
    if Path("/app-apps").is_dir():
        return Path("/app-apps")
    return repo_data


PERFIENT_DATA_ROOT = _resolve_repo_data_dir()
if PERFIENT_DATA_ROOT.is_dir() and str(PERFIENT_DATA_ROOT) not in sys.path:
    sys.path.insert(0, str(PERFIENT_DATA_ROOT))

EXTENSION_DATA_DIR = Path(os.environ.get("EXTENSION_DATA_DIR", str(PERFIENT_DATA_ROOT)))
AGENTS_DIR = Path(os.environ.get("AGENTS_DIR", str(PERFIENT_DATA_ROOT / "agents")))
SKILLS_DIR = Path(os.environ.get("SKILLS_DIR", str(PERFIENT_DATA_ROOT / "skills")))
PLUGIN_MANIFEST_DIR = Path(os.environ.get("PLUGINS_DIR", str(EXTENSION_DATA_DIR / "plugins")))
APP_MANIFEST_DIR = EXTENSION_DATA_DIR / "apps"
INFERENCE_DIR = PERFIENT_DATA_ROOT / "inference"
WORKFLOWS_DIR = PERFIENT_DATA_ROOT / "workflows"
APP_SANDBOX_DIR = EXTENSION_DATA_DIR / ".sandboxes"
PLUGIN_SECRET_DIR = EXTENSION_DATA_DIR / ".secrets"
EXTENSION_SECRET_KEY_PATH = Path(os.environ.get("EXTENSION_SECRET_KEY_PATH", "/app-data/extension-secrets.key"))
EXTENSION_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


# Perfient Router (EU-compliant cloud routing, ZDR & vLLM-ready)
PERFIENT_CLOUD_ROUTER_URL = os.environ.get("PERFIENT_CLOUD_ROUTER_URL", "").strip().rstrip("/")
PERFIENT_CLOUD_ROUTER_API_KEY = os.environ.get("PERFIENT_CLOUD_ROUTER_API_KEY", "").strip()
PERFIENT_ROUTER_DEFAULT_MODEL = os.environ.get("PERFIENT_ROUTER_DEFAULT_MODEL", "perfient/mistral-small-eu-free").strip() or "perfient/mistral-small-eu-free"
PERFIENT_ROUTER_ENFORCE_ZDR = os.environ.get("PERFIENT_ROUTER_ENFORCE_ZDR", "1").strip() == "1"
PERFIENT_ROUTER_FREE_RPM = _int_env("PERFIENT_ROUTER_FREE_RPM", 20)
PERFIENT_ROUTER_PAID_RPM = _int_env("PERFIENT_ROUTER_PAID_RPM", 60)

# Server-only EU provider credentials and endpoints (never exposed to client bundles)
MISTRAL_EU_API_KEY = os.environ.get("MISTRAL_EU_API_KEY", "").strip()
MISTRAL_EU_BASE_URL = os.environ.get("MISTRAL_EU_BASE_URL", "https://api.mistral.ai/v1/chat/completions").strip()
SCALEWAY_EU_API_KEY = os.environ.get("SCALEWAY_EU_API_KEY", "").strip()
SCALEWAY_EU_BASE_URL = os.environ.get("SCALEWAY_EU_BASE_URL", "https://api.scaleway.ai/v1/chat/completions").strip()
AZURE_OPENAI_EU_API_KEY = os.environ.get("AZURE_OPENAI_EU_API_KEY", "").strip()
AZURE_OPENAI_EU_ENDPOINT = os.environ.get("AZURE_OPENAI_EU_ENDPOINT", "").strip().rstrip("/")
AZURE_OPENAI_EU_API_VERSION = os.environ.get("AZURE_OPENAI_EU_API_VERSION", "2024-10-21").strip()
VERTEX_EU_API_KEY = os.environ.get("VERTEX_EU_API_KEY", "").strip()
VERTEX_EU_PROJECT = os.environ.get("VERTEX_EU_PROJECT", "").strip()
VERTEX_EU_LOCATION = os.environ.get("VERTEX_EU_LOCATION", "europe-west4").strip()
PERFIENT_ROUTER_VLLM_URL = os.environ.get("PERFIENT_ROUTER_VLLM_URL", "").strip()
PERFIENT_ROUTER_VLLM_API_KEY = os.environ.get("PERFIENT_ROUTER_VLLM_API_KEY", "").strip()

# Server-only Polar Merchant of Record billing configuration
POLAR_ACCESS_TOKEN = os.environ.get("POLAR_ACCESS_TOKEN", "").strip()
POLAR_WEBHOOK_SECRET = os.environ.get("POLAR_WEBHOOK_SECRET", "").strip()
POLAR_SERVER = os.environ.get("POLAR_SERVER", "production").strip().lower() or "production"
POLAR_SUCCESS_URL = os.environ.get("POLAR_SUCCESS_URL", "").strip()
POLAR_CHECKOUT_URL = os.environ.get("POLAR_CHECKOUT_URL", "").strip()
POLAR_CREDIT_PACKS_JSON = os.environ.get("POLAR_CREDIT_PACKS_JSON", "").strip()

def resolve_remote_access_config(
    *,
    public_base_url: Optional[str] = None,
    custom_app_domain: Optional[str] = None,
    frp_subdomain: Optional[str] = None,
    default_app_domain: str = "box.perfient.com",
) -> dict[str, str]:
    """Normalize remote access URL, custom app base domain, and tunnel subdomain.

    Handles single-label PERFIENT_CUSTOM_APP_DOMAIN (e.g. "alpha") by treating it
    as the box subdomain and resolving the base custom app domain from
    PERFIENT_PUBLIC_BASE_URL or defaulting to "box.perfient.com".
    """
    raw_public = (
        os.environ.get("PERFIENT_PUBLIC_BASE_URL", "")
        if public_base_url is None
        else public_base_url
    ).strip().rstrip("/")
    raw_app_domain = (
        os.environ.get("PERFIENT_CUSTOM_APP_DOMAIN", "")
        if custom_app_domain is None
        else custom_app_domain
    ).strip().lstrip(".").lower()
    raw_subdomain = (
        os.environ.get("FRP_SUBDOMAIN", "")
        if frp_subdomain is None
        else frp_subdomain
    ).strip().lower()

    parsed_public = (
        urlparse(raw_public if "://" in raw_public else f"https://{raw_public}")
        if raw_public
        else None
    )
    public_scheme = (parsed_public.scheme or "https") if parsed_public else "https"
    public_host = (parsed_public.hostname or "").strip().lower() if parsed_public else ""
    public_port = f":{parsed_public.port}" if parsed_public and parsed_public.port else ""

    subdomain = raw_subdomain
    base_domain = raw_app_domain
    if base_domain and "." not in base_domain:
        # A single label such as "alpha" is the box subdomain, not the base wildcard domain.
        if not subdomain:
            subdomain = base_domain
        if public_host and "." in public_host:
            if subdomain and public_host.startswith(f"{subdomain}."):
                candidate = public_host[len(subdomain) + 1 :]
                base_domain = candidate if "." in candidate else default_app_domain
            elif public_host != subdomain:
                base_domain = public_host
            else:
                base_domain = default_app_domain
        else:
            base_domain = default_app_domain
    elif not base_domain:
        base_domain = default_app_domain

    if subdomain and base_domain.startswith(f"{subdomain}."):
        remainder = base_domain[len(subdomain) + 1 :]
        if "." in remainder:
            base_domain = remainder

    remote_domain = raw_public
    if subdomain and base_domain:
        qualified_host = f"{subdomain}.{base_domain}"
        if not remote_domain:
            remote_domain = f"https://{qualified_host}"
        elif public_host in {base_domain, subdomain}:
            # Upgrade bare base domain (e.g. https://box.perfient.com) to https://alpha.box.perfient.com.
            remote_domain = f"{public_scheme}://{qualified_host}{public_port}"

    remote_host = ""
    if remote_domain:
        parsed_remote = urlparse(remote_domain if "://" in remote_domain else f"https://{remote_domain}")
        remote_host = (parsed_remote.hostname or "").strip().lower()

    return {
        "remote_domain": remote_domain,
        "remote_host": remote_host,
        "custom_app_domain": base_domain,
        "subdomain": subdomain,
    }


PERFIENT_LOCAL_DOMAIN = os.environ.get("PERFIENT_LOCAL_DOMAIN", "http://localhost").strip().rstrip("/") or "http://localhost"
PERFIENT_PUBLIC_BASE_URL = os.environ.get("PERFIENT_PUBLIC_BASE_URL", "").strip().rstrip("/")
PERFIENT_CUSTOM_APP_DOMAIN = resolve_remote_access_config()["custom_app_domain"]

FRP_SERVER_ADDR = os.environ.get("FRP_SERVER_ADDR", "").strip()
FRP_SERVER_PORT = _int_env("FRP_SERVER_PORT", 7000)
FRP_AUTH_TOKEN = os.environ.get("FRP_AUTH_TOKEN", "").strip()
FRP_SUBDOMAIN = os.environ.get("FRP_SUBDOMAIN", "").strip()
FRP_SSH_REMOTE_PORT = _int_env("FRP_SSH_REMOTE_PORT", 6000)

AUTH_DB_PATH = os.environ.get("AUTH_DB_PATH", "/data/.perfient/auth.sqlite3")
SESSION_TTL_HOURS = int(os.environ.get("SESSION_TTL_HOURS", "168"))  # 7 days
ALLOW_USER_CREATION = os.environ.get("ALLOW_USER_CREATION", "1") == "1"
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "1") == "1"
AUTH_ALLOWED_USERS = {u.strip() for u in os.environ.get("AUTH_ALLOWED_USERS", "").split(",") if u.strip()}

GAIA_CONTAINER_NAME = os.environ.get("GAIA_CONTAINER_NAME", "gaia")
LEMONADE_CONTAINER_NAME = os.environ.get("LEMONADE_CONTAINER_NAME", "lemonade")
WEB_GATEWAY_CONTAINER_NAME = os.environ.get("WEB_GATEWAY_CONTAINER_NAME", "perfient_web_gateway")
SEARXNG_CONTAINER_NAME = os.environ.get("SEARXNG_CONTAINER_NAME", "perfient_searxng")
SEARXNG_URL = os.environ.get("SEARXNG_URL", "http://perfient-searxng:8080")
GAIA_EGRESS_NETWORK = os.environ.get("GAIA_EGRESS_NETWORK", "perfient-gaia-egress")

PHOTOS_THUMBNAIL_CACHE_DIR = Path(os.environ.get("PHOTOS_THUMBNAIL_CACHE_DIR", "/app-data/photos-thumbnails"))

BUILTIN_COMPOSE_APPS = {}

BUILTIN_CORE_APPS = {}

DEFAULT_NETWORK_ROUTING = {
    "mode": "disabled",  # "disabled", "gateway", "repeater"
    "gateway": {
        "wan_interface": "enp2s0",
        "lan_interface": "enp3s0",
        "lan_ip": "192.168.8.1",
        "lan_netmask": "255.255.255.0",
        "wifi_ssid": "Perfient-Secure-6E",
        "wifi_password": "PerfientSecurePassword123!",
        "wifi_band": "5g",
        "wifi_channel": "auto",
        "dhcp_enabled": True,
        "dhcp_start": 100,
        "dhcp_limit": 150,
        "dhcp_lease": "12h",
        "nat_masquerade": True,
        "firewall_enabled": True,
    },
    "repeater": {
        "upstream_ssid": "",
        "upstream_password": "",
        "upstream_bssid": "",
        "boosted_ssid": "Perfient-Boosted-WiFi",
        "boosted_password": "",
        "lan_ip": "192.168.18.1",
        "lan_netmask": "255.255.255.0",
        "dhcp_enabled": True,
        "dhcp_start": 100,
        "dhcp_limit": 150,
        "dhcp_lease": "12h",
    },
    "promiscuous_mode": {
        "enp2s0": False,
        "wlan0": False,
    },
}

DEFAULT_BOX_SETTINGS = {
    "device_access": True,  # True = Remote tunnel active (accessible outside LAN), False = Local LAN only
    "ai_write_access": False,
    "internet_access": False,
    "relaxed_web_query": False,
    "internet_access_agents": ["general"],
    "internet_access_plugins": [],
    "internet_access_apps": [],
    "perfient_router_model": PERFIENT_ROUTER_DEFAULT_MODEL,
    "app_states": {
        "files": True,
        "chat": True,
        "photos": True,
    },
    "network_routing": DEFAULT_NETWORK_ROUTING,
    "terminal_access_level": "extended",  # "restricted", "extended" (default), or "full"
    "terminal_auto_run": False,
    "terminal_custom_allowed_commands": ["mkdir", "touch", "ls", "rm", "cp", "mv", "cat"],
    "terminal_allow_chaining": False,
}
