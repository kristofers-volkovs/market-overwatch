# Maybe features

Ideas that were looked at and put off. Nothing here is planned; each says what is known so far, so that it need not be found out again.

## A video of real Discord in the pull request

**Put off 2026-12-28:** it needs a second Discord account, which the owner does not want to create now.

**What for:** the pipeline's video shows the look-alike. A second video would show how the same messages look in the real client.

**How it would work:**

1. Once, by hand: `make discord-login` opens a browser window with a profile of its own, kept outside git. The owner signs in there with a second account that is only in the test server.
2. The video step opens the test channel (`DISCORD_CONTRACT_CHANNEL_ID`, its name ending in `spam-1`) in that browser and starts recording.
3. The bot posts the messages of the feature's scenario, as `make discord-contract` does, but slowly: each stays about two seconds, and all are deleted at the end.
4. The video is saved as `<branch>-<scenario>-real-discord.webm` and attached to the pull request beside the first one.

**What it cannot show:** commands being typed or buttons being pressed. That would take a script acting as a person, and Discord forbids automating normal accounts and may close them ([Discord's article](https://support.discord.com/hc/articles/115002192352)). The script would only open the channel and watch. That is still close to the rule, which is why it must not be the owner's own account.

**To mind:**

- The repository is public: whatever the window shows, names of servers and members included, would be too.
- A reply only the owner sees, such as `/overwatch list`, would be shown as an ordinary message.
- A login that has run out has to stop the step with a clear text, not fail the pipeline.

**The other way, without a second account:** a slow mode of `make discord-contract`, and the owner records the screen. No risk for an account, but by hand each time.
