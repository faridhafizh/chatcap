"""Interactive Textual TUI launcher for Chatcap."""

from __future__ import annotations

from typing import Any

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import (
    Button,
    Checkbox,
    Footer,
    Header,
    Input,
    Label,
    RadioButton,
    RadioSet,
    Static,
)


def _split_csv(value: str) -> list[str] | None:
    items = [part.strip() for part in value.split(",") if part.strip()]
    return items or None


class LauncherApp(App[dict[str, Any] | None]):
    """Interactive form to configure and start a Chatcap capture session."""

    CSS = """
    Screen {
        align: center middle;
    }

    #card {
        width: 72;
        max-width: 95%;
        height: auto;
        max-height: 100%;
        border: round $primary;
        padding: 1 2;
        background: $surface;
    }

    #title {
        text-style: bold;
        color: $accent;
        margin-bottom: 0;
    }

    .field-label {
        margin-top: 1;
        color: $text-muted;
    }

    #mode-set {
        layout: horizontal;
        height: auto;
        border: none;
        padding: 0;
        margin-top: 0;
    }

    #mode-set RadioButton {
        margin-right: 2;
    }

    #append {
        margin-top: 1;
    }

    #error {
        color: $error;
        margin-top: 1;
        height: auto;
    }

    #actions {
        margin-top: 1;
        height: auto;
        align: right middle;
    }

    #actions Button {
        margin-left: 1;
    }
    """

    BINDINGS = [
        Binding("escape", "cancel", "Quit", show=True),
        Binding("ctrl+c", "cancel", "Quit", show=False),
    ]

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with VerticalScroll(id="card"):
            yield Static("Chatcap — New Capture", id="title")

            yield Label("YouTube Video / Live URL *", classes="field-label")
            yield Input(
                placeholder="https://www.youtube.com/watch?v=...",
                id="video-url",
            )

            yield Label("Mode", classes="field-label")
            with RadioSet(id="mode-set"):
                yield RadioButton("Auto (detect)", value=True, id="mode-auto")
                yield RadioButton("Live Chat", id="mode-live")
                yield RadioButton("Comments", id="mode-comments")

            yield Label("Output JSON file (optional)", classes="field-label")
            yield Input(placeholder="my_live_chat.json", id="output-file")

            yield Label(
                "Keyword filter (optional, comma-separated)", classes="field-label"
            )
            yield Input(placeholder="e.g. giveaway, question", id="keywords")

            yield Label(
                "User filter (optional, comma-separated)", classes="field-label"
            )
            yield Input(placeholder="e.g. @creator, moderator", id="users")

            yield Checkbox("Append to existing output file", id="append")
            yield Static("", id="error")

            with Horizontal(id="actions"):
                yield Button("Quit", id="btn-quit")
                yield Button("Start Capture", variant="primary", id="btn-start")
        yield Footer()

    def on_mount(self) -> None:
        self.title = "Chatcap"
        self.sub_title = "Interactive Launcher"
        self.query_one("#video-url", Input).focus()

    def on_radio_set_changed(self, event: RadioSet.Changed) -> None:
        if event.radio_set.id != "mode-set":
            return
        output_input = self.query_one("#output-file", Input)
        output_input.placeholder = (
            "my_comments.json"
            if event.pressed.id == "mode-comments"
            else "my_live_chat.json"
        )

    def on_input_submitted(self, _event: Input.Submitted) -> None:
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-start":
            self._submit()
        elif event.button.id == "btn-quit":
            self.action_cancel()

    def action_cancel(self) -> None:
        self.exit(None)

    def _submit(self) -> None:
        url_input = self.query_one("#video-url", Input)
        video_url = url_input.value.strip()
        if not video_url:
            self.query_one("#error", Static).update("Please enter a YouTube URL.")
            url_input.focus()
            return

        if self.query_one("#mode-comments", RadioButton).value:
            mode = "comments"
        elif self.query_one("#mode-live", RadioButton).value:
            mode = "live"
        else:
            mode = "auto"
        output_raw = self.query_one("#output-file", Input).value.strip()
        keywords_raw = self.query_one("#keywords", Input).value
        users_raw = self.query_one("#users", Input).value
        append = self.query_one("#append", Checkbox).value

        self.exit(
            {
                "video_url": video_url,
                "output_file": output_raw or None,
                "comment_mode": mode == "comments",
                "mode": mode,
                "keywords": _split_csv(keywords_raw),
                "users": _split_csv(users_raw),
                "append": append,
            }
        )


def run_launcher() -> dict[str, Any] | None:
    """Run the interactive launcher and return ChatcapApp kwargs, or None if cancelled."""
    return LauncherApp().run()
