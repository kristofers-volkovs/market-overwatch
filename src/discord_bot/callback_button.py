"""A message button that calls a function."""

from collections.abc import Awaitable
from typing import Protocol

import discord


class OnClick(Protocol):
    def __call__(
        self, *, interaction: discord.Interaction[discord.Client]
    ) -> Awaitable[None]: ...


class CallbackButton(discord.ui.Button[discord.ui.View]):
    def __init__(
        self,
        *,
        label: str,
        on_click: OnClick,
        style: discord.ButtonStyle = discord.ButtonStyle.secondary,
        row: int | None = None,
    ) -> None:
        super().__init__(label=label, style=style, row=row)
        self.__on_click = on_click

    async def callback(self, interaction: discord.Interaction[discord.Client]) -> None:
        await self.__on_click(interaction=interaction)
