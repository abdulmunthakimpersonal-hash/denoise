<p align="center"><img src=".github/icon.png" width="96" alt=""></p>
<h1 align="center">Denoise</h1>
<p align="center">Cleans up voice recordings and videos, on your own computer.</p>
<p align="center"><a href="https://github.com/abdulmunthakimpersonal-hash/denoise/releases/latest"><img src=".github/download.svg" width="300" alt="Download for Windows"></a></p>
<p align="center"><sub>Windows 10 or 11, 64-bit. Free. On the page that opens, get the file that ends in <code>setup.exe</code>.</sub></p>

Drop in a sound file or a video. Denoise listens to it, says in plain words what is wrong, and suggests the fix. You press one button and compare: the original and the cleaned version switch without a gap, at the same loudness.

- **It only fixes what is wrong.** Background noise, a muffled voice, echo, distortion, too quiet or too loud.
- **Three ways to treat a voice.** *Keep* takes the noise away and leaves the voice as it is. *Repair* rebuilds damaged parts. *Studio* makes a muffled or phone-quality voice again.
- **Your sound never leaves your PC.** No account, no upload, no cloud.
- **Your original stays as it is.** The result is a new file, in `Videos\Denoise`. In a video only the sound is changed, not the picture.
- **It runs in the background,** below other programs, and cleans one recording at a time.
- **It learns the sound you like.** Hear a few versions of your own recording without knowing which is which, and pick the best, twice. Every voice you clean after that gets your sound.
- **More when you want it:** tone, sharp s sounds, even volume, rumble, loudness, and WAV, FLAC, MP3 or M4A.
- **Claude can use it too.** Ask Claude to clean a file and watch it happen in the app.

## The first start

1. Get the setup program from [the latest release](https://github.com/abdulmunthakimpersonal-hash/denoise/releases/latest) and open it.
2. Windows does not know the maker of this program yet, so it warns you. Choose *More info*, then *Run anyway*. `SHA256SUMS.txt` on the release page lets you check that your file is the real one.
3. Denoise shows what your PC does not have yet, and gets it when you click:
   - **The AI models, about 1.1 GB.** Without them there is a simpler noise remover.
   - **FFmpeg, 119 MB,** only if your PC has none. Denoise needs it to open files.

You can stop the download and carry on later. Every file is checked before it is used. After that, cleaning works without internet.

Your PC needs a 64-bit processor by Intel or AMD. *Studio* used about 1.2 GB of memory in our test. A graphics card is not needed: on Windows 11 *Studio* uses the graphics chip that most processors have, and without one it only takes longer.

## Use it from Claude

In Claude Code, run this once in PowerShell:

```powershell
claude mcp add denoise --scope user -- "$env:LOCALAPPDATA\Denoise\python\python.exe" "$env:LOCALAPPDATA\Denoise\app\mcp.py"
```

In the Claude desktop app, open Settings, Developer, Edit Config and add this, with your own user name in both paths. Then close Claude completely and open it again.

```json
{ "mcpServers": { "denoise": {
  "command": "C:\\Users\\YOUR NAME\\AppData\\Local\\Denoise\\python\\python.exe",
  "args": ["C:\\Users\\YOUR NAME\\AppData\\Local\\Denoise\\app\\mcp.py"] } } }
```

Then start a new session and ask:

> Clean the audio of C:\Videos\interview.mp4

Claude sees file names, measurements and settings. The sound itself is not sent to it.

## What to expect

**Studio can change how someone sounds.** It does not filter the voice, it makes it again. It may also get unclear words wrong. Listen before you publish, and use *Keep* when it has to stay exactly that person's voice. *Repair* can blur words too.

**What is gone stays gone.** Words that are buried in noise or cut off do not come back.

**Music gets gentle noise removal only.** The voice models would damage it.

These are measurements from one laptop with a small processor (Intel i5-1155G7) and no graphics card, with other programs open:

| | Speed | Share of the PC | Memory |
|---|---|---|---|
| Simple noise remover, with treble | about 8 times faster than real time | 16% | 288 MB |
| AI noise model | about 1.2 to 1.5 times faster than real time | 24% | 206 to 429 MB |
| Repair | about 1.5 times faster than real time | 21% | 623 MB |
| Studio, with the graphics chip in the processor | one minute of sound takes about 40 s to 1 min | 10% | about 1.2 GB |
| Changing tone, loudness or format afterwards | about a second for a short recording | | |

And this is how close the result came to a perfect recording, in decibels. Higher is better. The voices were made by a computer, which is easier than real life:

| | Before | Simple noise remover | AI noise model |
|---|---|---|---|
| Hiss | 4.7 | 18.6 | 20.4 |
| Fan | 11.0 | 18.5 | 19.3 |
| Traffic | 5.4 | 13.0 | 15.9 |
| Background chatter | 9.8 | 14.2 | 16.1 |
| Keyboard clicks | 9.8 | 9.8 | 19.6 |
| Quiet recording with hiss | 9.7 | 21.9 | 23.5 |

Numbers do not say how natural it sounds. This is the first version: the AI models have not been measured on music, on recordings longer than two and a half minutes, or on many different PCs.

## Privacy

Denoise works on your PC and only listens there, on `127.0.0.1`. It has no account, no statistics and no advertising. It goes online for two things:

| When | Where |
|---|---|
| It looks for a new version: when it opens, and every six hours while it is open | GitHub |
| It gets the AI models and FFmpeg, after your click | GitHub and Hugging Face |

They see what any website sees, such as your internet address, but nothing about your recordings. The window uses WebView2 by Microsoft, which belongs to Windows. If your PC does not have it, the setup program gets it from Microsoft.

## Updates

Denoise updates itself. It gets a new version in the background, checks its signature, and puts it in when you close the window, so the next time you open Denoise it is simply the new one. It never does that while it is cleaning or Claude is at work. Your recordings and settings stay.

To turn updates off, run this in PowerShell and open Denoise again. To turn them back on, run it with `on` instead of `off`.

```powershell
setx DENOISE_UPDATES off
```

## Remove it

Windows Settings, Apps, Denoise, Uninstall. Your finished files always stay. Tick the box for app data to delete the library and the AI models as well.

## Something is wrong?

[Tell us about it](https://github.com/abdulmunthakimpersonal-hash/denoise/issues). Everybody can read what you write there, so do not attach private recordings.

## Licence

**All rights reserved.** You may install and use Denoise for free, also at work, and the recordings you clean with it are yours. You may not copy, change, share or sell it, or use its code or design to make something else. The [LICENSE](LICENSE) has the exact terms.

It contains and uses work by others, which keeps its own licences: [NOTICES.md](NOTICES.md).
