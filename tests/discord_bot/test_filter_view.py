import logging
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from pytest_mock import MockerFixture

from src.app import FilterForm
from src.discord_bot.filter_view import (
    FILTER_PROMPT_TIMEOUT_SECONDS,
    ChoicePicker,
    FilterPrompt,
    RangeChoicePicker,
    RangeModal,
    TextModal,
)
from src.products import FilterChoice, FilterField, FilterKind, FilterValue
from src.scrapers.sslv.filter_form import parse_filter_form
from tests.discord_bot.conftest import (
    NewInteraction,
    button_labeled,
    button_labels,
    ephemeral_reply,
)
from tests.scrapers.sslv.conftest import read_fixture

if TYPE_CHECKING:
    # Importing it at run time hits a circular import inside discord.py.
    from discord.types.interactions import SelectMessageComponentInteractionData

TARGET_URL = "https://www.ss.lv/lv/real-estate/flats/riga/centre/sell/"
VIDEO_URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
CONFIRM_LABEL = "Start"
ALREADY_CONFIRMED_REPLY = "Already started."
SUBMITTED_REPLY = "Scrape started: ..."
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
def submit_filters(mocker: MockerFixture) -> AsyncMock:
    mock: AsyncMock = mocker.AsyncMock(return_value=SUBMITTED_REPLY)
    return mock


@pytest.fixture
async def prompt(
    form: FilterForm, submit_filters: AsyncMock, error_service_mock: AsyncMock
) -> FilterPrompt:
    """Built inside the event loop, as discord.py needs for stop() to finish the view."""
    return FilterPrompt(
        form=form,
        pages=2,
        confirm_label=CONFIRM_LABEL,
        already_confirmed_reply=ALREADY_CONFIRMED_REPLY,
        submit_filters=submit_filters,
        error_service=error_service_mock,
    )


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


def pick(*, select: discord.ui.Select[discord.ui.View], values: list[str]) -> None:
    """Hold `values` as picked, the way discord.py does when a select interaction arrives."""
    data: SelectMessageComponentInteractionData = {
        "component_type": 3,
        "custom_id": select.custom_id,
        "values": values,
    }
    select._refresh_state(MagicMock(spec=discord.Interaction), data)


def assert_redrawn(*, interaction: MagicMock, prompt: FilterPrompt) -> None:
    interaction.response.edit_message.assert_awaited_once_with(
        content=prompt.render(), view=prompt
    )


class TestLayout:
    def test_heading_names_the_pages_when_given(
        self,
        form: FilterForm,
        submit_filters: AsyncMock,
        error_service_mock: AsyncMock,
    ) -> None:
        prompt = FilterPrompt(
            form=form,
            pages=3,
            confirm_label=CONFIRM_LABEL,
            already_confirmed_reply=ALREADY_CONFIRMED_REPLY,
            submit_filters=submit_filters,
            error_service=error_service_mock,
        )

        assert prompt.render() == (
            f"Filters for <{TARGET_URL}>, 3 page(s)\nNo filters yet."
        )

    def test_heading_without_pages_names_only_the_target(
        self,
        form: FilterForm,
        submit_filters: AsyncMock,
        error_service_mock: AsyncMock,
    ) -> None:
        prompt = FilterPrompt(
            form=form,
            confirm_label=CONFIRM_LABEL,
            already_confirmed_reply=ALREADY_CONFIRMED_REPLY,
            submit_filters=submit_filters,
            error_service=error_service_mock,
        )

        assert prompt.render() == f"Filters for <{TARGET_URL}>\nNo filters yet."

    async def test_render_lists_chosen_filters(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.range_submitted(
            interaction=interaction,
            field=fields_by_label["Cena"],
            minimum="",
            maximum="300",
        )
        await prompt.choice_picked(
            interaction=interaction,
            field=fields_by_label["Stāv."],
            choice_value=choice_value(
                fields_by_label=fields_by_label, label="Stāv.", choice_label="lietota"
            ),
        )

        assert prompt.render() == (
            f"Filters for <{TARGET_URL}>, 2 page(s)\n  Cena: max 300\n  Stāv.: lietota"
        )

    def test_add_filter_select_offers_the_first_25_fields_and_logs_a_warning(
        self,
        submit_filters: AsyncMock,
        error_service_mock: AsyncMock,
        caplog: pytest.LogCaptureFixture,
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
                form=form,
                pages=1,
                confirm_label=CONFIRM_LABEL,
                already_confirmed_reply=ALREADY_CONFIRMED_REPLY,
                submit_filters=submit_filters,
                error_service=error_service_mock,
            )

        [add_filter] = selects(view=prompt)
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

    def test_long_labels_are_cut_to_discord_limits(
        self, submit_filters: AsyncMock, error_service_mock: AsyncMock
    ) -> None:
        field = FilterField(key="long", label="L" * 200, kind=FilterKind.TEXT)
        form = FilterForm(target_url=TARGET_URL, fields=(field,))

        prompt = FilterPrompt(
            form=form,
            pages=1,
            confirm_label="C" * 100,
            already_confirmed_reply=ALREADY_CONFIRMED_REPLY,
            submit_filters=submit_filters,
            error_service=error_service_mock,
        )

        [add_filter] = selects(view=prompt)
        assert len(add_filter.options[0].label) == 100
        assert all(len(label) <= 80 for label in button_labels(view=prompt))


class TestOpenFieldInput:
    async def test_add_filter_pick_opens_the_picked_fields_input(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        [add_filter] = selects(view=prompt)
        pick(select=add_filter, values=[fields_by_label["Modelis"].key])

        await add_filter.callback(interaction)

        assert sent_modal(interaction=interaction).title == "Modelis"

    async def test_range_text_field_opens_a_two_input_popup(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.open_field_input(
            interaction=interaction,
            field=fields_by_label["Cena"],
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
        await prompt.open_field_input(
            interaction=interaction,
            field=fields_by_label["Modelis"],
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
        await prompt.open_field_input(
            interaction=interaction,
            field=fields_by_label["Sērija"],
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

        await prompt.open_field_input(
            interaction=interaction,
            field=fields_by_label["Iela"],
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
        await prompt.open_field_input(
            interaction=interaction,
            field=fields_by_label["Istabas"],
        )

        view = swapped_view(interaction=interaction)
        room_values = [choice.value for choice in fields_by_label["Istabas"].choices]
        minimum, maximum = selects(view=view)
        assert [option.value for option in minimum.options] == room_values
        assert [option.value for option in maximum.options] == room_values
        assert button_labels(view=view) == ["Set", "Back"]
        assert view.timeout == FILTER_PROMPT_TIMEOUT_SECONDS


class TestSetting:
    async def test_a_refusal_of_long_text_fits_a_message(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.text_submitted(
            interaction=interaction, field=fields_by_label["Iela"], text="x" * 4000
        )

        interaction.response.send_message.assert_awaited_once()
        [reply] = interaction.response.send_message.await_args.args
        assert reply.startswith("Iela: no option matches 'xxx")
        assert len(reply) == 2000

    async def test_bad_range_gets_a_short_reply_and_changes_nothing(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.range_submitted(
            interaction=interaction,
            field=fields_by_label["Cena"],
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
        price_field = fields_by_label["Cena"]
        await prompt.range_submitted(
            interaction=interaction, field=price_field, minimum="", maximum="500"
        )
        await prompt.text_submitted(
            interaction=interaction,
            field=fields_by_label["Modelis"],
            text="3060",
        )

        await prompt.range_submitted(
            interaction=interaction, field=price_field, minimum="", maximum="300"
        )

        assert [value.label for value in prompt.chosen] == ["Cena", "Modelis"]
        assert prompt.chosen[0] == PRICE_MAX_300

    async def test_text_submitted_sets_a_text_filter(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        model_field = fields_by_label["Modelis"]

        await prompt.text_submitted(
            interaction=interaction, field=model_field, text=" 3060 "
        )

        assert prompt.chosen == (
            FilterValue(
                key=model_field.key, label="Modelis", value="3060", display="3060"
            ),
        )
        assert_redrawn(interaction=interaction, prompt=prompt)

    async def test_typed_choice_with_one_match_is_set(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        street_field = fields_by_label["Iela"]

        await prompt.text_submitted(
            interaction=interaction, field=street_field, text="brivibas"
        )

        assert prompt.chosen == (
            FilterValue(
                key=street_field.key,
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
            field=fields_by_label["Iela"],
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
            field=fields_by_label["Iela"],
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
            field=fields_by_label["Iela"],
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
        condition_field = fields_by_label["Stāv."]
        used = choice_value(
            fields_by_label=fields_by_label, label="Stāv.", choice_label="lietota"
        )

        await prompt.choice_picked(
            interaction=interaction, field=condition_field, choice_value=used
        )

        assert prompt.chosen == (
            FilterValue(
                key=condition_field.key, label="Stāv.", value=used, display="lietota"
            ),
        )
        assert_redrawn(interaction=interaction, prompt=prompt)

    async def test_range_choice_dropdowns_picked_and_set_apply_the_range(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        rooms_field = fields_by_label["Istabas"]
        await prompt.open_field_input(interaction=interaction, field=rooms_field)
        view = swapped_view(interaction=interaction)
        minimum, maximum = selects(view=view)
        pick(select=minimum, values=["2"])
        pick(select=maximum, values=["4"])
        interaction.response.reset_mock()

        await button_labeled(view=view, label="Set").callback(interaction)

        assert prompt.chosen == (
            FilterValue(
                key=rooms_field.key,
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
        rooms_field = fields_by_label["Istabas"]
        await prompt.open_field_input(interaction=interaction, field=rooms_field)
        view = swapped_view(interaction=interaction)
        minimum, _ = selects(view=view)
        pick(select=minimum, values=["3"])
        interaction.response.reset_mock()

        await button_labeled(view=view, label="Set").callback(interaction)

        assert prompt.chosen == (
            FilterValue(
                key=rooms_field.key, label="Istabas", minimum="3", display="min 3"
            ),
        )
        assert_redrawn(interaction=interaction, prompt=prompt)


class TestButtons:
    async def test_back_returns_to_the_prompt_unchanged(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.open_field_input(
            interaction=interaction,
            field=fields_by_label["Sērija"],
        )
        interaction.response.reset_mock()

        await prompt.show_filters(interaction=interaction)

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
            field=fields_by_label["Cena"],
            minimum="",
            maximum="300",
        )
        interaction.response.reset_mock()

        await prompt.clear(interaction=interaction)

        assert prompt.chosen == ()
        assert_redrawn(interaction=interaction, prompt=prompt)
        assert prompt.render().endswith("No filters yet.")

    async def test_confirm_submits_the_filters_and_becomes_the_reply(
        self,
        prompt: FilterPrompt,
        interaction: MagicMock,
        submit_filters: AsyncMock,
        fields_by_label: dict[str, FilterField],
    ) -> None:
        await prompt.range_submitted(
            interaction=interaction,
            field=fields_by_label["Cena"],
            minimum="",
            maximum="300",
        )
        interaction.response.reset_mock()

        await prompt.confirm(interaction=interaction)

        submit_filters.assert_awaited_once_with(filters=(PRICE_MAX_300,))
        interaction.response.edit_message.assert_awaited_once_with(
            content=SUBMITTED_REPLY, view=None, suppress_embeds=True
        )
        assert prompt.is_finished()
        interaction.response.send_message.assert_not_awaited()

    async def test_cancel_removes_the_components(
        self, prompt: FilterPrompt, interaction: MagicMock, submit_filters: AsyncMock
    ) -> None:
        await prompt.cancel(interaction=interaction)

        interaction.response.edit_message.assert_awaited_once_with(
            content="Cancelled.", view=None
        )
        assert prompt.is_finished()
        submit_filters.assert_not_awaited()


class TestOnError:
    @pytest.mark.parametrize("already_answered", [False, True])
    async def test_an_error_from_anywhere_in_the_prompt_is_saved_and_answered(
        self,
        prompt: FilterPrompt,
        new_interaction: NewInteraction,
        error_service_mock: AsyncMock,
        already_answered: bool,
    ) -> None:
        price = FilterField(key="price", label="Cena", kind=FilterKind.RANGE_TEXT)
        condition = FilterField(
            key="condition",
            label="Stāv.",
            kind=FilterKind.CHOICE,
            choices=(FilterChoice(value="used", label="lietota"),),
        )
        views: list[discord.ui.View | discord.ui.Modal] = [
            prompt,
            RangeModal(prompt=prompt, field=price),
            TextModal(prompt=prompt, field=price),
            ChoicePicker(prompt=prompt, field=condition),
            RangeChoicePicker(prompt=prompt, field=condition),
        ]
        for view in views:
            interaction = new_interaction()
            interaction.response.is_done.return_value = already_answered
            error = RuntimeError("secret")

            if isinstance(view, discord.ui.Modal):
                await view.on_error(interaction, error)
            else:
                await view.on_error(interaction, error, view.children[0])

            assert (
                ephemeral_reply(interaction=interaction)
                == "Something went wrong. See the log."
            )
            error_service_mock.save.assert_awaited_with(error=error)
