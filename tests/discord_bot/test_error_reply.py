from unittest.mock import AsyncMock, MagicMock

import pytest

from src.discord_bot.error_reply import answer_unexpected_error


async def test_the_answer_goes_out_before_the_error_is_saved(
    interaction: MagicMock, error_service_mock: AsyncMock
) -> None:
    interaction.response.is_done.return_value = False

    async def save(**_: object) -> None:
        interaction.response.send_message.assert_awaited_once()

    error_service_mock.save.side_effect = save

    await answer_unexpected_error(
        interaction=interaction,
        error=RuntimeError("broke"),
        error_service=error_service_mock,
    )

    error_service_mock.save.assert_awaited_once()


async def test_an_error_is_saved_also_when_discord_refuses_the_answer(
    interaction: MagicMock, error_service_mock: AsyncMock
) -> None:
    interaction.response.is_done.return_value = False
    interaction.response.send_message.side_effect = ConnectionError("refused")
    error = RuntimeError("broke")

    with pytest.raises(ConnectionError):
        await answer_unexpected_error(
            interaction=interaction, error=error, error_service=error_service_mock
        )

    error_service_mock.save.assert_awaited_once_with(error=error)
