"""An in-memory browser host, so the whole App can run under pytest."""

import asyncio
import json
from collections.abc import Callable
from typing import cast

from chugg import shell
from chugg.app import App
from chugg.browser import Proxy as HostProxy


class Proxy:
    def __init__(self, callback: Callable[..., object]) -> None:
        self.callback = callback

    def __call__(self, *args: object) -> object:
        return self.callback(*args)

    def destroy(self) -> None:
        pass


class FakeHost:
    def __init__(self, claim: str) -> None:
        self.claimed = claim
        self.stored: dict[str, object] = {"progress": [], "preferences": None}
        self.markup = ""
        self.prepared: list[shell.Prepared] = []
        self.bound = False

    def render(self, markup: str, focus: str) -> None:
        self.markup = markup

    def bind(self, callback: HostProxy) -> None:
        self.bound = True

    async def snapshot(self) -> str:
        return json.dumps(self.stored)

    async def transact(self, callback: HostProxy) -> str:
        result = cast(str, cast(Proxy, callback)(json.dumps(self.stored)))
        self.stored = json.loads(result)
        return result

    def download(self, contents: str, filename: str) -> None:
        pass

    async def persist(self) -> bool:
        return False

    def environment(self) -> str:
        return json.dumps({"standalone": False, "android": False, "online": True})

    def date(self, timestamp: int) -> str:
        return ""

    def scroll(self) -> None:
        pass

    async def update(self) -> None:
        pass

    def claim(self) -> str:
        claimed, self.claimed = self.claimed, "null"
        return claimed

    def prepare(self, data: str) -> None:
        self.prepared.append(json.loads(data))


async def drain(app: App) -> None:
    """Let every task the app spawned (storage writes, reply timers) finish."""
    while app.tasks:
        await asyncio.gather(*list(app.tasks), return_exceptions=True)
        # Finished tasks leave the set from a done callback, which needs one loop turn.
        await asyncio.sleep(0)


def start(host: FakeHost) -> App:
    async def main() -> App:
        app = App(host, Proxy)
        await app.initialize()
        await asyncio.gather(*app.tasks)
        return app

    return asyncio.run(main())
