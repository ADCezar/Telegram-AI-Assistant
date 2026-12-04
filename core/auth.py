"""Single-user Telegram authorization gate."""

from __future__ import annotations

import logging

from telegram import Update

logger = logging.getLogger(__name__)


def is_authorized(update: Update, allowed_user_id: int) -> bool:
    """Verify that the incoming Telegram update belongs to the allowed user."""
    user = update.effective_user
    if user is None:
        logger.warning("Rejected update without effective_user.")
        return False
    if user.id != allowed_user_id:
        logger.warning("Rejected unauthorized Telegram access from user_id=%s", user.id)
        return False
    return True
