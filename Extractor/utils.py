from config import PREMIUM_LOGS

async def forward_to_log(message, title):
    """Forward message to logs channel (safe if PREMIUM_LOGS is None)"""
    if PREMIUM_LOGS:
        try:
            await message.forward(PREMIUM_LOGS)
        except Exception as e:
            print(f"Log forward error: {e}")
