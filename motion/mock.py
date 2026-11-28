"""動作のモック: ロボットは動かさず、再生した動作名を記録してログに出すだけ"""

import logging

logger = logging.getLogger(__name__)


class MockMotionPlayer:
    def __init__(self):
        self.played: list[str] = []

    def play(self, clip: str) -> None:
        logger.info("[mock] 動作を再生: %s", clip)
        self.played.append(clip)
