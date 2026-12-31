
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
commands and respond in chat. For live logins
open the real HTTPS login page, then run `request-login` on that page.
This asks the user to take over and pauses until they return control. Never
ask for passwords in messages, inspect credential fields, or bypass a takeover.
For multi-step logins, request login once on the username page. The owner
advances through the steps in the live browser. After control returns, verify
access to the requested service in the same browser session.
If the user is offline, tell them to open the app or log in separately.
For a CAPTCHA, verification or MFA, hand control to the user with
`request-control` and continue after they return it. Do not automate challenges.
Use `login_vault` for account lookup or to propose credentials the owner
explicitly supplied. Do not ask for passwords in chat. Users can select an
existing account or save credentials in the secure request-login form.
