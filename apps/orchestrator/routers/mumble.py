"""Mumble voice channel management API endpoints."""

from __future__ import annotations

import logging

from fastapi import APIRouter
from pydantic import BaseModel

from apps.orchestrator.services.mumble_service import MumbleService
from apps.orchestrator.state import AppState

logger = logging.getLogger("ridge.mumble.router")

router = APIRouter(tags=["mumble"])


class MumbleAssignRequest(BaseModel):
    """Payload for assigning a rig to a voice channel."""

    rig_id: str
    channel: str


class MumbleUnassignRequest(BaseModel):
    """Payload for removing a rig's channel assignment."""

    rig_id: str


class AdminJoinRequest(BaseModel):
    """Payload for joining Mumble voice comms from the Admin PC."""

    channel: str | None = None
    username: str | None = None


class AdminChannelRequest(BaseModel):
    """Payload for switching the Admin PC voice room."""

    channel: str | None = None


class AdminMuteRequest(BaseModel):
    """Payload for muting or unmuting the Admin PC voice user."""

    muted: bool


def create_router(state: AppState, mumble_service: MumbleService) -> APIRouter:
    """Create the Mumble router bound to state and the Mumble service."""

    @router.get("/mumble/status")
    async def get_mumble_status() -> dict[str, object]:
        """Return Mumble service status: connection, channels, users."""
        return mumble_service.get_status()

    @router.get("/mumble/assignments")
    async def get_assignments() -> dict[str, str]:
        """Return all rig → channel assignments."""
        return state.get_mumble_assignments()

    @router.post("/mumble/assign")
    async def assign_rig(req: MumbleAssignRequest) -> dict[str, object]:
        """Assign a rig to a voice channel."""
        logger.info("Assigning %s to channel '%s'", req.rig_id, req.channel)
        return mumble_service.assign_rig(req.rig_id, req.channel)

    @router.post("/mumble/unassign")
    async def unassign_rig(req: MumbleUnassignRequest) -> dict[str, str]:
        """Remove a rig from its voice channel."""
        logger.info("Unassigning %s from voice channel", req.rig_id)
        return mumble_service.unassign_rig(req.rig_id)

    @router.post("/mumble/start_client/{rig_id}")
    async def start_mumble_client(rig_id: str) -> dict[str, str]:
        """Send a command to a rig to launch its Mumble client."""
        from apps.orchestrator.services.dispatcher import dispatch_command_async
        from shared.constants import COMMAND_PORT

        rig = state.get_rig(rig_id)
        if not rig:
            return {"status": "error", "message": "Rig not found"}

        ip = str(rig.get("ip", ""))
        if not ip or ip == "web-kiosk":
            return {"status": "error", "message": "Rig has no valid IP"}

        logger.info("Sending START_MUMBLE to %s (%s)", rig_id, ip)
        await dispatch_command_async(ip, COMMAND_PORT, {"action": "START_MUMBLE"})
        return {"status": "success", "message": f"Mumble launch sent to {rig_id}"}

    @router.get("/mumble/admin/status")
    async def get_admin_comms_status() -> dict[str, object]:
        """Return Admin PC voice comms status, room counts, and link."""
        return mumble_service.get_admin_comms_status(force_refresh=True)

    @router.post("/mumble/admin/join")
    async def join_admin_comms(req: AdminJoinRequest) -> dict[str, object]:
        """Launch or move the Admin PC Mumble client into the chosen voice room."""
        logger.info("Admin joining voice comms (channel=%s)", req.channel)
        return mumble_service.join_admin_comms(channel=req.channel, username=req.username)

    @router.post("/mumble/admin/channel")
    async def switch_admin_channel(req: AdminChannelRequest) -> dict[str, object]:
        """Switch the Admin PC voice room without relaunching the client."""
        logger.info("Admin switching voice room to %s", req.channel)
        return mumble_service.move_admin_comms(channel=req.channel)

    @router.post("/mumble/admin/mute")
    async def set_admin_mute(req: AdminMuteRequest) -> dict[str, object]:
        """Mute or unmute the Admin PC voice user."""
        return mumble_service.set_admin_mute(muted=req.muted)

    @router.post("/mumble/admin/leave")
    async def leave_admin_comms() -> dict[str, object]:
        """Leave voice comms and close the Admin PC Mumble client."""
        logger.info("Admin leaving voice comms")
        return mumble_service.leave_admin_comms()

    return router
