
## Live browser

When browsing interactively use `python /root/.pi/agent/skills/browser-control/scripts/browser_control.py`
for every browser action. Its Playwright pages are visible to the owner in pi.lot.
Use `--session NAME` before the command to reuse a window, or a new name for
another independent window. `windows` lists open pages. Use `--page ID` before
the command to target a popup. Do not start a separate browser for these tasks.
Close an unneeded tab with `--page ID close`. On user request, close the
entire browser profile and clear its saved cookies with `--page ID close-session`.
Browser tabs and UI views
belong to the originating pi conversation. Use `render_ui` for custom HTML
or Markdown (inline or separate window) and include a brief summary in chat.
If `windows` reports live browser unavailable, use normal standalone browser
commands and respond in chat. If sign-in requires the owner, ask them to open pi.lot.

### Signing in

For Google mail, events, contacts and files use the `google-workspace` skill
first. Direct the owner to **Menu → Google account** for missing grants.
Never use browser credentials to work around a declined Google permission.

1. Reuse the current browser session and check access to the requested service
   first.
   Check `windows` for a new tab. On an account chooser, select the requested
   account or let the owner choose if unclear. Wait for a username or password field.
2. Use `login_vault` with `action=lookup` for the exact HTTPS sign-in origin.
   One matching account is used automatically. For multiple matches, tell
   the owner to choose an account in pi.lot. With no match, write a short
   message in their language **before** `request-login`, e.g. “To open your
   dashboard, I need your sign-in. Please enter it in the secure pi.lot
   form. I'll continue automatically.” Never request credentials in chat,
   read input values, search files for browser passwords, or collect secrets via `render_ui`.
3. Run `--page ID request-login` once on the actual sign-in tab. pi.lot
   handles supported multi-step forms. If no form is found, check the page
   and tab, navigate to the correct sign-in form and retry only there.
   For manual sign-in, MFA or CAPTCHA, use `--page ID request-control`
   if the owner doesn't already have control. Never automate challenges,
   bypass a takeover, or retry a cancelled request.
4. When control returns, verify access to the requested service in the same
   browser session, then continue the task. If the provider blocks sign-in,
   explain the specific error and stop retrying.
