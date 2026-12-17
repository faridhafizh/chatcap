import unittest

from chatcap.launcher import LauncherApp


class TestLauncherApp(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_returns_none(self) -> None:
        app = LauncherApp()
        async with app.run_test(size=(80, 40)) as pilot:
            await pilot.press("escape")
        self.assertIsNone(app.return_value)

    async def test_empty_url_shows_error_and_stays_open(self) -> None:
        app = LauncherApp()
        async with app.run_test(size=(80, 40)) as pilot:
            await pilot.click("#btn-start")
            err = str(app.query_one("#error").render())
            self.assertIn("Please enter a YouTube URL", err)
            await pilot.press("escape")
        self.assertIsNone(app.return_value)

    async def test_submit_with_options(self) -> None:
        app = LauncherApp()
        async with app.run_test(size=(80, 40)) as pilot:
            app.query_one("#video-url").value = "https://www.youtube.com/watch?v=abc123"
            await pilot.click("#mode-comments")
            self.assertEqual(
                app.query_one("#output-file").placeholder,
                "my_comments.json",
            )
            app.query_one("#output-file").value = "out.json"
            app.query_one("#keywords").value = "giveaway, question"
            app.query_one("#users").value = "@alice"
            await pilot.click("#append")
            await pilot.click("#btn-start")

        self.assertEqual(
            app.return_value,
            {
                "video_url": "https://www.youtube.com/watch?v=abc123",
                "output_file": "out.json",
                "comment_mode": True,
                "mode": "comments",
                "keywords": ["giveaway", "question"],
                "users": ["@alice"],
                "append": True,
            },
        )
