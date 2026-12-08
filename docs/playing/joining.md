# Joining queues

Every channel FragQ is enabled on has one or more queues. You can join them in four ways, and they all
do the same thing.

## With the queue panel

If the channel has a [queue panel](../queue-panel/panel.md), press <span class="dbtn green">➕ Join</span>.
With several queues, each has its own **Join *queue*** button. <span class="dbtn red">✖️ Leave</span>
removes you from every queue on the channel, or drops you out of a check-in, like `!notready`. The bot's reply is only visible to you, so the channel
stays clean.

## With chat commands

| Type | What it does |
|---|---|
| `++` | Join the channel's default queues |
| `+4v4-pickup` or `+4v4` | Join a queue by name or [alias](../reference/queue-settings.md#general) |
| `!add` / `!j` | Join the default queues; `!add duel 4v4` joins several by name |
| `--` | Leave all queues |
| `-duel` | Leave one queue |
| `!remove` / `!l` | Leave all queues; `!remove duel` leaves one |
| `!who` | List who is in each queue |

Leaving also works during a check-in: `--`, `!remove` and the **Leave** button drop you out of it, like
`!notready`. Once the match has started, ask for a substitute with `!subme` instead.

`!` is the default prefix; a channel can use another one (**Command prefix**, `prefix`). The default
queues are those with **is default** (`is_default`) turned on.

## With slash commands

`/add`, `/remove` and `/who` work like their chat versions, with the queue names offered as you type.

## Player roles

A queue can offer roles, such as Offense, Defense or Sniper. Picking one is optional, and only tells the
others what you want to play.

- **Join button or `/add`:** after you join, FragQ shows the roles in a message only you can see. Press
  one to take it, or **No role**. You can press another while you wait to change it.
- **Chat:** type the role after the queue, `!add ctf sniper` or `+ctf sniper`, or pick it after joining with
  `!role sniper`. `!role none` drops it, and `!role` lists the roles and how many players have each.
- **Full roles:** a role can be limited to a number of players per team (the queue's **Max Duplicate
  Roles**). When it's full, you still join
  the queue, without a role, and can pick another.

Your role shows next to your name on the queue panel, in `!who` and in the match message. With random
teams or matchmaking, FragQ splits each role as evenly as it can between the two teams; in a draft, the
captains see everyone's role. If a check-in fails, players who go back to the queue keep their role.

## Staying in the queue

FragQ removes players who aren't around anymore. What applies depends on the channel's
[auto-remove settings](../reference/channel-settings.md#auto-remove):

- **Offline:** you are removed when your Discord status goes offline. `!allow_offline` (`!ao`)
  keeps you in the queues while offline, until your next match. Run it again to switch it off.
- **AFK:** you are removed when you go idle (AFK).
- **Expire timer:** you are removed a while after your last `!add`. `!expire 1h30m` sets your own timer
  for now, `/expire_default` sets the timer you get every time you join, and `!expire` shows it.

## Who can't join

- **Paused queues:** a moderator can [pause the channel](../queue-panel/moderators.md#pause-queue).
  Join buttons turn grey and `!add` replies that joining is paused. Moderators can still add players.
- **Blacklist / whitelist roles:** a channel or queue can refuse members with a blacklist role, or only
  accept members with a whitelist role.
- **Noadds:** moderators can ban a player from the queues for a while with `/noadds add`.
- **Linked Steam account:** on a queue with
  [Require linked Steam IDs](../administration/steam.md#require-linked-steam-ids) on, FragQ asks for your
  Steam ID the first time you join it. Other queues you add to at the same time you join straight away.
  See [Linking Steam](steam.md).
- **Already in a match:** you can't join while you are in a match that hasn't finished.

## Promoting a queue

`!promote` (or `/promote`) pings the channel's or queue's **Promotion role** with how many players are
still needed. Members subscribe to that role with `/subscribe` and leave it with `/unsubscribe`. The
channel's **Promotion delay** limits how often a queue can be promoted.

Next: [Matches](matches.md).
