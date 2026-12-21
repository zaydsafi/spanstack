"""Spanstack Studio backend (Milestones 7-9): workspace, editor services,
terminal, tasks, git, logs, file watching, the .spans debugger, the
visual builder API, the Data view API (/api/data/*) and the
Marketplace API (/api/marketplace/*, local/private registry).

``create_studio_app(workspace)`` builds the HTTP/WebSocket application;
the access token is at ``app.state["studio_token"]`` and all services
on the StudioContext at ``app.state["studio"]``.  Python debugging is
PLANNED (launching a .py file in the debugger is an explicit error).
"""

from spanstack_studio.app import StudioContext, __version__, create_studio_app
from spanstack_studio.data_service import DataService
from spanstack_studio.debugger import DebugSession
from spanstack_studio.errors import StudioError
from spanstack_studio.git_service import GitService
from spanstack_studio.logs import LogStore
from spanstack_studio.marketplace_service import MarketplaceService
from spanstack_studio.tasks import TaskRunner
from spanstack_studio.terminal import TerminalSession
from spanstack_studio.watcher import FileWatcher
from spanstack_studio.workspace import Workspace

__all__ = [
    "DebugSession",
    "FileWatcher",
    "GitService",
    "LogStore",
    "MarketplaceService",
    "StudioContext",
    "StudioError",
    "TaskRunner",
    "TerminalSession",
    "DataService",
    "Workspace",
    "__version__",
    "create_studio_app",
]
