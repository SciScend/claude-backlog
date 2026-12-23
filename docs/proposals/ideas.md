# Ideas, not tasks yet

## A clearer wait line when the weekly limit stops a task (2026-12-23)

**Now:** a task that waits because of the weekly line ("never above" less
"keep for me") shows "Waiting until 01:39 AM, weekly ceiling reached, less
what is kept for you".

**Why it misleads:**

- The time is only the next hourly check, not when the task can go on. That
  can be hours later, because what is kept shrinks by about 0.3 points an
  hour.
- It does not say which limit is meant. When the common line and the task's
  own weekly budget are both 15%, it looks as if the budget stopped the task.

**Idea:** name the limit and the figures, and call the time a check, for
example "Weekly limit for all tasks: 13% of ~15%, checks again at 01:39 AM".
Possibly also when the task is expected to go on, and that lowering "Keep
for me" lets it go on now.

**To keep in mind:** the board must not parse nightshift's text; the figures
have to come from its JSON.
