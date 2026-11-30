# Hermes Android Link

Link Hermes to an Android phone over Wi-Fi. Hermes can text the people you name. The phone and the PC stay on the same Wi-Fi. USB is only the first connection, and again after the phone reboots.

The USB plug-in and the Wi-Fi link are already in this folder. Copy the folder and run setup. That is the whole job.

The program listens on `127.0.0.1` only. It does not open a port on the internet.

## What stays on your PC

Your phone numbers, the phone's Wi-Fi address, the SSH address, and the token are written only to `config.json` and `state/token`. Both are listed in `.gitignore`. Leave them there. Do not paste them into a chat, a note, or a commit.

`config.example.json` is empty on purpose. The program refuses to text anyone until you add a contact.

## What you need

- Hermes
- An Android phone with Google Messages
- A PC on the same Wi-Fi as the phone
- Python 3
- USB debugging, the first time

## AI setup

An AI can install this. Read `AGENTS.md`, then run:

```text
py -3 link.py setup
```

Follow the printed lines. Ask the person only when a line says `NEED_USER`. The last line is `READY` or `STOP`.

The person has to tap Allow on the USB debugging prompt. The person has to turn on Developer options. If the PC cannot read the phone's Wi-Fi address, ask for it once. Ask for one allowed contact once. Ask for an SSH address only when Hermes runs on another computer.

## Set up by hand

1. Copy this folder to the PC that will talk to the phone.
2. Plug the phone in and turn on USB debugging.
3. Run `py -3 link.py setup`.
4. Add one contact:

```text
py -3 link.py setup --contact Alex=15555550100
```

`15555550100` is a sample number. Use the real number on the PC. It stays in `config.json`.

5. Leave this window open:

```text
Start Hermes Android Link.bat
```

Hermes, on the same PC, sends through the local link:

```text
py -3 hermes_phone.py --check
py -3 hermes_phone.py --to Alex --body "On the way"
```

There is no default recipient. A name or number that is not in `config.json` is refused. The phone must be unlocked. A text is sent only when the draft on screen matches, the recipient is that contact, and the Send button is visible.

## Hermes on another computer

Ask for the SSH address once, then:

```text
py -3 link.py setup --ssh-host root@203.0.113.10
py -3 link.py install-remote
py -3 link.py tunnel
```

`203.0.113.10` is a documentation address. Use the computer where Hermes actually runs. The tunnel listens on `127.0.0.1` at both ends. On the Hermes computer:

```text
python3 ~/.hermes/scripts/hermes_phone.py --to Alex --body "On the way"
```

## Search phrases

People looking for this are usually trying to:

- hermes android phone wifi
- hermes text from android
- adb wifi hermes sms
- link hermes to an android phone
- hermes send a text over wifi
- adb usb then wifi hermes
