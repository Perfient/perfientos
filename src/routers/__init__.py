"""
Perfient Core OS Platform API Routers
"""
from routers.auth import router as auth_router
from routers.billing import router as billing_router
from routers.chats import router as chats_router
from routers.settings import router as settings_router
from routers.system import router as system_router
from routers.extensions import router as extensions_router
from routers.iaas import router as iaas_router
from routers.backup import router as backup_router
from routers.device import router as device_router
from routers.users import router as users_router
from routers.network import router as network_router
from routers.power import router as power_router
from routers.power_monitor import router as power_monitor_router
from routers.tfa import router as tfa_router
from routers.mirror import router as mirror_router
from routers.workflows import router as workflows_router
from routers.dashboard import router as dashboard_router
from routers.apps import router as apps_router
from routers.watchdog import router as watchdog_router

__all__ = [
    "auth_router",
    "billing_router",
    "chats_router",
    "settings_router",
    "system_router",
    "extensions_router",
    "iaas_router",
    "backup_router",
    "device_router",
    "users_router",
    "network_router",
    "power_router",
    "power_monitor_router",
    "tfa_router",
    "mirror_router",
    "workflows_router",
    "dashboard_router",
    "apps_router",
    "watchdog_router",
]
