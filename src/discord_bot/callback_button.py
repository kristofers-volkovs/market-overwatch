"""A message button that calls a function; with an emoji alone it is an icon."""

from collections.abc import Awaitable
from typing import Any, Protocol

import discord


class OnClick(Protocol):
    def __call__(
        self, *, interaction: discord.Interaction[discord.Client]
    ) -> Awaitable[None]: ...


class CallbackButton(discord.ui.Button[Any]):
    def __init__(
        self,
        *,
        label: str | None = None,
        emoji: str | None = None,
        on_click: OnClick,
        style: discord.ButtonStyle = discord.ButtonStyle.secondary,
        disabled: bool = False,
    ) -> None:
        super().__init__(label=label, emoji=emoji, style=style, disabled=disabled)
        self.__on_click = on_click

    async def callback(self, interaction: discord.Interaction[discord.Client]) -> None:
        await self.__on_click(interaction=interaction)
