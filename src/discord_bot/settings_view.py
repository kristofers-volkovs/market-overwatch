"""The /settings message: every setting with its value, and a window to change one."""

from typing import Any

import discord

from src.app import (
    ErrorService,
    SettingInputError,
    SettingKey,
    SettingsService,
    SettingSummary,
)
from src.discord_bot.box_view import VIEW_TIMEOUT_SECONDS, BoxView
from src.discord_bot.error_reply import answer_unexpected_error, send_ephemeral_reply

MAX_VALUE_LENGTH = 10


def settings_text(settings: tuple[SettingSummary, ...]) -> str:
    lines = [f"**{setting.name}:** {setting.value}" for setting in settings]
    return "\n".join(["## Settings", *lines])


class SettingsView(BoxView):
    def __init__(
        self, *, settings_service: SettingsService, error_service: ErrorService
    ) -> None:
        self.__settings_service = settings_service
        settings = settings_service.list_settings()
        super().__init__(
            items=[
                discord.ui.TextDisplay(settings_text(settings)),
                discord.ui.ActionRow(SettingSelect(view=self, settings=settings)),
            ],
            error_service=error_service,
        )

    async def open_window(
        self, *, interaction: discord.Interaction[discord.Client], key: SettingKey
    ) -> None:
        [setting] = [
            setting
            for setting in self.__settings_service.list_settings()
            if setting.key is key
        ]
        await interaction.response.send_modal(
            SettingModal(view=self, setting=setting, error_service=self._error_service)
        )

    async def change_setting(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        setting: SettingSummary,
        text: str,
    ) -> None:
        refusal: str | None = None
        try:
            await self.__settings_service.edit(key=setting.key, text=text)
        except SettingInputError as error:
            refusal = f"{setting.name}: {error.msg}."
        # Also when refused: a select drawn anew lets the same setting be picked again.
        await self.replace_with(
            interaction=interaction,
            view=SettingsView(
                settings_service=self.__settings_service,
                error_service=self._error_service,
            ),
        )
        if refusal is not None:
            await send_ephemeral_reply(interaction=interaction, text=refusal)


class SettingSelect(discord.ui.Select[Any]):
    def __init__(
        self, *, view: SettingsView, settings: tuple[SettingSummary, ...]
    ) -> None:
        super().__init__(
            placeholder="Edit setting",
            options=[
                discord.SelectOption(
                    label=setting.name,
                    value=setting.key,
                    description=f"Default: {setting.default}",
                )
                for setting in settings
            ],
        )
        self.__settings_view = view

    async def callback(self, interaction: discord.Interaction[discord.Client]) -> None:
        await self.__settings_view.open_window(
            interaction=interaction, key=SettingKey(self.values[0])
        )


class SettingModal(discord.ui.Modal):
    """A window for one setting's new value, filled in with the current one."""

    def __init__(
        self,
        *,
        view: SettingsView,
        setting: SettingSummary,
        error_service: ErrorService,
    ) -> None:
        super().__init__(title=setting.name, timeout=VIEW_TIMEOUT_SECONDS)
        self.__settings_view = view
        self.__setting = setting
        self.__error_service = error_service
        self.__value: discord.ui.TextInput[discord.ui.Modal] = discord.ui.TextInput(
            label="New value",
            default=setting.value,
            placeholder=setting.input_hint,
            max_length=MAX_VALUE_LENGTH,
        )
        self.add_item(self.__value)

    async def on_submit(
        self, interaction: discord.Interaction[discord.Client], /
    ) -> None:
        await self.__settings_view.change_setting(
            interaction=interaction, setting=self.__setting, text=self.__value.value
        )

    async def on_error(
        self,
        interaction: discord.Interaction[discord.Client],
        error: Exception,
        _item: discord.ui.Item[Any] | None = None,
        /,
    ) -> None:
        await answer_unexpected_error(
            interaction=interaction, error=error, error_service=self.__error_service
        )
