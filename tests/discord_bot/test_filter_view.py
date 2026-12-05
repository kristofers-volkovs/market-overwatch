import logging
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from pytest_mock import MockerFixture

from src.app import FilterForm
from src.discord_bot.filter_view import (
    FILTER_PROMPT_TIMEOUT_SECONDS,
    MAX_SELECT_OPTIONS,
    FilterPrompt,
)
from src.products import FilterField, FilterKind, FilterValue
from src.scrapers.sslv.filter_form import parse_filter_form
from tests.scrapers.sslv.conftest import read_fixture

if TYPE_CHECKING:
    # Importing it at run time hits a circular import inside discord.py.
    from discord.types.interactions import SelectMessageComponentInteractionData

TARGET_URL = "https://www.ss.lv/lv/real-estate/flats/riga/centre/sell/"
VIDEO_URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
CONFIRM_LABEL = "Start"
PRICE_MAX_300 = FilterValue(
    key="topt[8]", label="Cena", maximum="300", display="max 300"
)


@pytest.fixture(scope="module")
def fields_by_label() -> dict[str, FilterField]:
    """The saved flats page's six fields, then the video page's Modelis and Stāv."""
    flats_form = parse_filter_form(
        html=read_fixture("flats_list.html"), page_url=TARGET_URL
    )
    video_form = parse_filter_form(
        html=read_fixture("video_list.html"), page_url=VIDEO_URL
    )
    video_fields = {field.label: field for field in video_form.fields}
    fields = [*flats_form.fields, video_fields["Modelis"], video_fields["Stāv."]]
    return {field.label: field for field in fields}


@pytest.fixture
def form(fields_by_label: dict[str, FilterField]) -> FilterForm:
    return FilterForm(target_url=TARGET_URL, fields=tuple(fields_by_label.values()))


@pytest.fixture
def on_confirm(mocker: MockerFixture) -> AsyncMock:
    mock: AsyncMock = mocker.AsyncMock()
    return mock


@pytest.fixture
async def prompt(form: FilterForm, on_confirm: AsyncMock) -> FilterPrompt:
    """Built inside the event loop, as discord.py needs for stop() to finish the view."""
    return FilterPrompt(
        form=form, pages=2, confirm_label=CONFIRM_LABEL, on_confirm=on_confirm
    )


def key_of(*, fields_by_label: dict[str, FilterField], label: str) -> str:
    return fields_by_label[label].key


def choice_value(
    *, fields_by_label: dict[str, FilterField], label: str, choice_label: str
) -> str:
    [value] = [
        choice.value
        for choice in fields_by_label[label].choices
        if choice.label == choice_label
    ]
    return value


def sent_modal(*, interaction: MagicMock) -> discord.ui.Modal:
    interaction.response.send_modal.assert_awaited_once()
    interaction.response.edit_message.assert_not_awaited()
    modal: discord.ui.Modal = interaction.response.send_modal.await_args.args[0]
    return modal


def swapped_view(*, interaction: MagicMock) -> discord.ui.View:
    interaction.response.edit_message.assert_awaited_once()
    interaction.response.send_modal.assert_not_awaited()
    view: discord.ui.View = interaction.response.edit_message.await_args.kwargs["view"]
    return view


def text_inputs(
    *, modal: discord.ui.Modal
) -> list[discord.ui.TextInput[discord.ui.Modal]]:
    return [
        child for child in modal.children if isinstance(child, discord.ui.TextInput)
    ]


def selects(*, view: discord.ui.View) -> list[discord.ui.Select[discord.ui.View]]:
    return [child for child in view.children if isinstance(child, discord.ui.Select)]


def button_labels(*, view: discord.ui.View) -> list[str | None]:
    return [
        child.label for child in view.children if isinstance(child, discord.ui.Button)
    ]


def pick(*, select: discord.ui.Select[discord.ui.View], values: list[str]) -> None:
    """Hold `values` as picked, the way discord.py does when a select interaction arrives."""
    data: SelectMessageComponentInteractionData = {
        "component_type": 3,
        "custom_id": select.custom_id,
        "values": values,
    }
    select._refresh_state(MagicMock(spec=discord.Interaction), data)


def press(*, view: discord.ui.View, label: str) -> discord.ui.Button[discord.ui.View]:
    [button] = [
        child
        for child in view.children
        if isinstance(child, discord.ui.Button) and child.label == label
    ]
    return button


def assert_redrawn(*, interaction: MagicMock, prompt: FilterPrompt) -> None:
    interaction.response.edit_message.assert_awaited_once_with(
        content=prompt.render(), view=prompt
    )


class TestLayout:
    def test_render_lists_target_pages_and_chosen_filters(
        self, prompt: FilterPrompt
    ) -> None:
        assert (
            prompt.render() == f"Filters for <{TARGET_URL}>, 2 page(s)\nNo filters yet."
        )

    async def test_render_lists_chosen_filters(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.range_submitted(
            interaction=interaction,
            key=key_of(fields_by_label=fields_by_label, label="Cena"),
            minimum="",
            maximum="300",
        )
        await prompt.choice_picked(
            interaction=interaction,
            key=key_of(fields_by_label=fields_by_label, label="Stāv."),
            value=choice_value(
                fields_by_label=fields_by_label, label="Stāv.", choice_label="lietota"
            ),
        )

        assert prompt.render() == (
            f"Filters for <{TARGET_URL}>, 2 page(s)\n  Cena: max 300\n  Stāv.: lietota"
        )

    def test_add_filter_select_offers_the_first_25_fields_and_logs_a_warning(
        self, on_confirm: AsyncMock, caplog: pytest.LogCaptureFixture
    ) -> None:
        fields = tuple(
            FilterField(
                key=f"field {number}", label=f"Field {number}", kind=FilterKind.TEXT
            )
            for number in range(30)
        )
        form = FilterForm(target_url=TARGET_URL, fields=fields)

        with caplog.at_level(logging.WARNING):
            prompt = FilterPrompt(
                form=form, pages=1, confirm_label=CONFIRM_LABEL, on_confirm=on_confirm
            )

        [add_filter] = selects(view=prompt)
        assert MAX_SELECT_OPTIONS == 25
        assert [option.value for option in add_filter.options] == [
            f"field {number}" for number in range(25)
        ]
        assert [record.levelno for record in caplog.records] == [logging.WARNING]

    def test_layout(self, prompt: FilterPrompt, form: FilterForm) -> None:
        [add_filter] = selects(view=prompt)

        assert add_filter.placeholder == "Add filter"
        assert [option.label for option in add_filter.options] == [
            field.label for field in form.fields
        ]
        assert button_labels(view=prompt) == ["Clear", CONFIRM_LABEL, "Cancel"]

    def test_long_labels_are_cut_to_discord_limits(self, on_confirm: AsyncMock) -> None:
        field = FilterField(key="long", label="L" * 200, kind=FilterKind.TEXT)
        form = FilterForm(target_url=TARGET_URL, fields=(field,))

        prompt = FilterPrompt(
            form=form, pages=1, confirm_label="C" * 100, on_confirm=on_confirm
        )

        [add_filter] = selects(view=prompt)
        assert len(add_filter.options[0].label) == 100
        assert all(len(label or "") <= 80 for label in button_labels(view=prompt))

    def test_times_out_after_15_minutes(self, prompt: FilterPrompt) -> None:
        assert FILTER_PROMPT_TIMEOUT_SECONDS == 900.0
        assert prompt.timeout == 900.0


class TestFieldPicked:
    async def test_range_text_field_opens_a_two_input_popup(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.field_picked(
            interaction=interaction,
            key=key_of(fields_by_label=fields_by_label, label="Cena"),
        )

        modal = sent_modal(interaction=interaction)
        inputs = text_inputs(modal=modal)
        assert modal.title == "Cena"
        assert len(inputs) == 2
        assert [text_input.required for text_input in inputs] == [False, False]

    async def test_text_field_opens_a_one_input_popup(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.field_picked(
            interaction=interaction,
            key=key_of(fields_by_label=fields_by_label, label="Modelis"),
        )

        modal = sent_modal(interaction=interaction)
        assert modal.title == "Modelis"
        assert len(text_inputs(modal=modal)) == 1

    async def test_small_choice_field_swaps_in_a_dropdown_with_back(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.field_picked(
            interaction=interaction,
            key=key_of(fields_by_label=fields_by_label, label="Sērija"),
        )

        view = swapped_view(interaction=interaction)
        [picker] = selects(view=view)
        assert [option.value for option in picker.options] == [
            choice.value for choice in fields_by_label["Sērija"].choices
        ]
        assert button_labels(view=view) == ["Back"]
        assert view.timeout == FILTER_PROMPT_TIMEOUT_SECONDS

    async def test_long_choice_field_opens_a_one_input_popup(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        assert len(fields_by_label["Iela"].choices) == 114

        await prompt.field_picked(
            interaction=interaction,
            key=key_of(fields_by_label=fields_by_label, label="Iela"),
        )

        modal = sent_modal(interaction=interaction)
        assert modal.title == "Iela"
        assert len(text_inputs(modal=modal)) == 1

    async def test_range_choice_field_swaps_in_two_dropdowns_with_set_and_back(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.field_picked(
            interaction=interaction,
            key=key_of(fields_by_label=fields_by_label, label="Istabas"),
        )

        view = swapped_view(interaction=interaction)
        room_values = [choice.value for choice in fields_by_label["Istabas"].choices]
        minimum, maximum = selects(view=view)
        assert [option.value for option in minimum.options] == room_values
        assert [option.value for option in maximum.options] == room_values
        assert button_labels(view=view) == ["Set", "Back"]
        assert view.timeout == FILTER_PROMPT_TIMEOUT_SECONDS


class TestSetting:
    async def test_range_submitted_sets_the_filter_and_redraws(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.range_submitted(
            interaction=interaction,
            key=key_of(fields_by_label=fields_by_label, label="Cena"),
            minimum="",
            maximum="300",
        )

        assert prompt.chosen == (PRICE_MAX_300,)
        assert_redrawn(interaction=interaction, prompt=prompt)

    async def test_bad_range_gets_a_short_reply_and_changes_nothing(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.range_submitted(
            interaction=interaction,
            key=key_of(fields_by_label=fields_by_label, label="Cena"),
            minimum="",
            maximum="cheap",
        )

        interaction.response.send_message.assert_awaited_once_with(
            "Cena: whole numbers only", ephemeral=True
        )
        assert prompt.chosen == ()
        interaction.response.edit_message.assert_not_awaited()

    async def test_setting_a_field_again_replaces_its_value(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        price_key = key_of(fields_by_label=fields_by_label, label="Cena")
        await prompt.range_submitted(
            interaction=interaction, key=price_key, minimum="", maximum="500"
        )
        await prompt.text_submitted(
            interaction=interaction,
            key=key_of(fields_by_label=fields_by_label, label="Modelis"),
            text="3060",
        )

        await prompt.range_submitted(
            interaction=interaction, key=price_key, minimum="", maximum="300"
        )

        assert [value.label for value in prompt.chosen] == ["Cena", "Modelis"]
        assert prompt.chosen[0] == PRICE_MAX_300

    async def test_text_submitted_sets_a_text_filter(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        model_key = key_of(fields_by_label=fields_by_label, label="Modelis")

        await prompt.text_submitted(
            interaction=interaction, key=model_key, text=" 3060 "
        )

        assert prompt.chosen == (
            FilterValue(key=model_key, label="Modelis", value="3060", display="3060"),
        )
        assert_redrawn(interaction=interaction, prompt=prompt)

    async def test_typed_choice_with_one_match_is_set(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        street_key = key_of(fields_by_label=fields_by_label, label="Iela")

        await prompt.text_submitted(
            interaction=interaction, key=street_key, text="brivibas"
        )

        assert prompt.chosen == (
            FilterValue(
                key=street_key,
                label="Iela",
                value=choice_value(
                    fields_by_label=fields_by_label,
                    label="Iela",
                    choice_label="Brīvības",
                ),
                display="Brīvības",
            ),
        )
        assert_redrawn(interaction=interaction, prompt=prompt)

    async def test_typed_choice_with_several_matches_lists_them(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.text_submitted(
            interaction=interaction,
            key=key_of(fields_by_label=fields_by_label, label="Iela"),
            text="br",
        )

        interaction.response.send_message.assert_awaited_once_with(
            "Iela: several options match: Brīvības, Bruņinieku, Pulkv. Brieža",
            ephemeral=True,
        )
        assert prompt.chosen == ()
        interaction.response.edit_message.assert_not_awaited()

    async def test_typed_choice_with_near_misses_says_none_matches(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.text_submitted(
            interaction=interaction,
            key=key_of(fields_by_label=fields_by_label, label="Iela"),
            text="brivbas",
        )

        interaction.response.send_message.assert_awaited_once()
        reply: str = interaction.response.send_message.await_args.args[0]
        assert reply.startswith("Iela: no option matches 'brivbas'; did you mean: ")
        assert "Brīvības" in reply
        assert prompt.chosen == ()

    async def test_typed_choice_with_no_match_says_so(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.text_submitted(
            interaction=interaction,
            key=key_of(fields_by_label=fields_by_label, label="Iela"),
            text="zzzz",
        )

        interaction.response.send_message.assert_awaited_once_with(
            "Iela: no option matches 'zzzz'", ephemeral=True
        )
        assert prompt.chosen == ()

    async def test_choice_picked_sets_and_returns_to_the_prompt(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        condition_key = key_of(fields_by_label=fields_by_label, label="Stāv.")
        used = choice_value(
            fields_by_label=fields_by_label, label="Stāv.", choice_label="lietota"
        )

        await prompt.choice_picked(
            interaction=interaction, key=condition_key, value=used
        )

        assert prompt.chosen == (
            FilterValue(
                key=condition_key, label="Stāv.", value=used, display="lietota"
            ),
        )
        assert_redrawn(interaction=interaction, prompt=prompt)

    async def test_range_choice_set_applies_both_sides(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        rooms_key = key_of(fields_by_label=fields_by_label, label="Istabas")

        await prompt.range_submitted(
            interaction=interaction, key=rooms_key, minimum="2", maximum="3"
        )

        assert [filter_value.display for filter_value in prompt.chosen] == ["2 to 3"]
        assert_redrawn(interaction=interaction, prompt=prompt)

    async def test_range_choice_dropdowns_picked_and_set_apply_the_range(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        rooms_key = key_of(fields_by_label=fields_by_label, label="Istabas")
        await prompt.field_picked(interaction=interaction, key=rooms_key)
        view = swapped_view(interaction=interaction)
        minimum, maximum = selects(view=view)
        pick(select=minimum, values=["2"])
        pick(select=maximum, values=["4"])
        interaction.response.reset_mock()

        await press(view=view, label="Set").callback(interaction)

        assert prompt.chosen == (
            FilterValue(
                key=rooms_key,
                label="Istabas",
                minimum="2",
                maximum="4",
                display="2 to 4",
            ),
        )
        assert_redrawn(interaction=interaction, prompt=prompt)

    async def test_range_choice_set_with_one_side_picked(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        rooms_key = key_of(fields_by_label=fields_by_label, label="Istabas")
        await prompt.field_picked(interaction=interaction, key=rooms_key)
        view = swapped_view(interaction=interaction)
        minimum, _ = selects(view=view)
        pick(select=minimum, values=["3"])
        interaction.response.reset_mock()

        await press(view=view, label="Set").callback(interaction)

        assert prompt.chosen == (
            FilterValue(key=rooms_key, label="Istabas", minimum="3", display="min 3"),
        )
        assert_redrawn(interaction=interaction, prompt=prompt)


class TestButtons:
    async def test_back_returns_to_the_prompt_unchanged(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.field_picked(
            interaction=interaction,
            key=key_of(fields_by_label=fields_by_label, label="Sērija"),
        )
        interaction.response.reset_mock()

        await prompt.back(interaction=interaction)

        assert prompt.chosen == ()
        assert_redrawn(interaction=interaction, prompt=prompt)

    async def test_clear_removes_all(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.range_submitted(
            interaction=interaction,
            key=key_of(fields_by_label=fields_by_label, label="Cena"),
            minimum="",
            maximum="300",
        )
        interaction.response.reset_mock()

        await prompt.clear(interaction=interaction)

        assert prompt.chosen == ()
        assert_redrawn(interaction=interaction, prompt=prompt)
        assert prompt.render().endswith("No filters yet.")

    async def test_confirm_disables_the_prompt_and_hands_over_the_filters(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        on_confirm: AsyncMock,
        fields_by_label: dict[str, FilterField],
        mocker: MockerFixture,
    ) -> None:
        second_interaction: MagicMock = mocker.MagicMock(spec=discord.Interaction)
        second_interaction.response = mocker.AsyncMock(spec=discord.InteractionResponse)
        await prompt.range_submitted(
            interaction=interaction,
            key=key_of(fields_by_label=fields_by_label, label="Cena"),
            minimum="",
            maximum="300",
        )
        interaction.response.reset_mock()

        await prompt.confirm(interaction=interaction)
        await prompt.confirm(interaction=second_interaction)

        on_confirm.assert_awaited_once_with(interaction, (PRICE_MAX_300,))
        second_interaction.response.send_message.assert_awaited_once_with(
            "Already started.", ephemeral=True
        )
        assert prompt.is_finished()
        assert all(
            isinstance(child, discord.ui.Select | discord.ui.Button) and child.disabled
            for child in prompt.children
        )
        interaction.response.edit_message.assert_not_awaited()
        interaction.response.send_message.assert_not_awaited()

    async def test_cancel_removes_the_components(
        self, prompt: FilterPrompt, interaction: MagicMock, on_confirm: AsyncMock
    ) -> None:
        await prompt.cancel(interaction=interaction)

        interaction.response.edit_message.assert_awaited_once_with(
            content="Cancelled.", view=None
        )
        assert prompt.is_finished()
        on_confirm.assert_not_awaited()
