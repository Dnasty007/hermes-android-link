# Setup for an AI

You can set up Hermes Android Link. The USB first connection and the Wi-Fi link are already written in this folder. Run the program and do what it prints. Ask the user only when a line says NEED_USER. Use these files as they are.

```text
py -3 link.py setup
```

Read every line. The last line is READY or STOP.

## Do this yourself

- Install Python 3 if `py` is missing and the user already asked you to set this up.
- Let setup install platform-tools when adb is missing. If Windows asks for approval, stop and let the user click it.
- When the last line is READY, leave `py -3 link.py serve` running. On Windows, `Start Hermes Android Link.bat` does that.
- On the same PC, Hermes calls `py -3 hermes_phone.py --to NAME --body TEXT`.
- If the user said Hermes runs on another computer, save the SSH address only after they give it: `py -3 link.py setup --ssh-host USER@HOST`. Then run `py -3 link.py install-remote` and leave `py -3 link.py tunnel` running.
- The token is copied by install-remote. Do not print it.

## Ask the user only for these

- usb_allow: tap Allow on the phone.
- usb: plug the phone in, turn on Developer options, and turn on USB debugging.
- phone_wifi: the phone's Wi-Fi address, once, and only if setup could not read it.
- contact: one name and one phone number Hermes is allowed to text.
- ssh_host: only when Hermes is on another computer. One SSH address, like `root@203.0.113.10`.
- An admin approval if Windows blocks the adb install.

## Never do this

- Do not write a new phone bridge. Setup already moves the phone from USB to Wi-Fi.
- Do not invent a phone number, a Wi-Fi address, or an SSH host.
- Do not print `config.json`, `state/token`, or the token.
- Do not put numbers, addresses, or the token in git. `config.json` and `state/` stay on the PC.
- Do not change `listen` away from `127.0.0.1`.
- Do not send a text to a name that was not added with `--contact`.
- Do not commit a screen dump. `state/ui.xml` is local.
