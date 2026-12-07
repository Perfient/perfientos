"""
Centralized schema definitions for PerfientOS.
"""
from core.schemas.chat import (
    ChatAttachment,
    ChatRecord,
    ChatRequest,
    FrontierStreamRequest,
)
from core.schemas.code import (
    AllowCommandRequest,
    CodeApplyRequest,
    CodeExecuteRequest,
    CodeFileChange,
)
from core.schemas.extensions import (
    ExtensionActionRequest,
    ExtensionCreateRequest,
)
from core.schemas.files import (
    BatchPathsRequest,
    BatchTransferRequest,
    FilePathRequest,
    FolderRequest,
    RenameRequest,
)
from core.schemas.settings import (
    BoxSettingsUpdate,
    SystemSettingsUpdate,
)
from core.schemas.auth import (
    LoginRequest,
    SetupRequest,
    UserCreateRequest,
    UserDeleteRequest,
    UserPasswordUpdateRequest,
    UserUsernameUpdateRequest,
)

__all__ = [
    "ChatAttachment",
    "ChatRecord",
    "ChatRequest",
    "FrontierStreamRequest",
    "AllowCommandRequest",
    "CodeApplyRequest",
    "CodeExecuteRequest",
    "CodeFileChange",
    "ExtensionActionRequest",
    "ExtensionCreateRequest",
    "BatchPathsRequest",
    "BatchTransferRequest",
    "FilePathRequest",
    "FolderRequest",
    "RenameRequest",
    "BoxSettingsUpdate",
    "SystemSettingsUpdate",
    "LoginRequest",
    "SetupRequest",
    "UserCreateRequest",
    "UserDeleteRequest",
    "UserPasswordUpdateRequest",
    "UserUsernameUpdateRequest",
]
