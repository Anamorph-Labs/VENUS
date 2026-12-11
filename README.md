<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="alvenus/studio_fonts/venus-lockup-dark.svg">
    <img src="alvenus/studio_fonts/venus-lockup-light.svg" alt="Venus by Anamorph Labs" width="320">
  </picture>
</p>

<h3 align="center">A free video editor that tells a story, on your own computer.</h3>

<p align="center">Website: <a href="https://anamorphlabs.com/venus/">anamorphlabs.com/venus</a></p>

<p align="center"><a href="https://anamorphlabs.com/venus/">Read the announcement</a></p>

<p align="center">
Tell your own language model the video you want, or hand it your footage. Venus lays out the story, your language model writes it,<br>
you read the storyboard, and nothing is made until you say yes.
</p>

- **From an idea.** Tell your language model one sentence. Venus lays it out by a story recipe (a hook, the steps, a turn, the payoff), your language model writes each scene, and Venus draws the pictures itself: no footage, no stock sites, no image generator credits.
- **From your footage.** Give it your script and your takes: it hears every take, picks the best one per line and cuts the video, with captions and a timeline for Premiere or Resolve.
- **From your clips and a song.** Every cut on the beat, the strongest moment on the drop, the fast "creative edit" look with cut-outs and light, or the RAPID cut: the subject frozen while other clips flip behind it through growing and shrinking shapes.
- **1080p or true 4K, in every shape.** 16:9, 9:16, 1:1 and 4:5. 4K (`--resolution 4k`) draws every word, line, chart and drawing at 3840 x 2160 (2160 x 3840 tall); it is never a 1080p video enlarged.
- **It checks the story, not only the pixels.** Does the hook make you stay, one idea per scene, a turn in the middle, an ending that lands, every number with its source. Then three directions to pick from at a glance.

Free and private: everything runs on your computer. No account, no API keys, no uploads. Each finished video ends with a small "Made with Venus" mark for its last two seconds; one switch turns it off (`alvenus mark off`). Free to use, including for paid client work; you may not resell Venus or offer it as a service (see [Licence](#licence)).

## Install in 3 steps

1. Get the code: `git clone https://github.com/Anamorph-Labs/Venus && cd Venus` (or **Code > Download ZIP** above).
2. Run the installer:
   - **Windows:** double-click **Install Venus** (`Install Venus.bat`) and run it twice the first time (the first run installs FFmpeg, the second finishes the install). If Windows shows a *"Windows protected your PC"* notice for a file from a downloaded ZIP, click **More info > Run anyway**. (By hand: `powershell -ExecutionPolicy Bypass -File install.ps1`.)
   - **macOS or Linux:** `bash install.sh`.

   It checks Python 3.10+, adds FFmpeg if it is missing, keeps Venus in its own folder and downloads the free models once.
3. Open your language model (Claude Code, Codex or any coding assistant) in the Venus folder and tell it the video you want: *"Make a 30-second explainer about why we dream"*, or *"Cut my takes in ~/Desktop/shoot with this script"*. It takes it from there ([AGENTS.md](AGENTS.md) is its guide, and [CRAFT.md](CRAFT.md) teaches it to read a cut like an editor). It shows you the storyboard first and makes nothing until you say yes.

**What Venus doesn't do.** It doesn't make AI pictures, AI video, voices or music: it uses yours, draws its own pictures and makes its own sound effects. It doesn't write the words (your language model does, with you), and it never downloads media, uploads or posts anything.

Your language model checks for new versions at the start of each session, and `alvenus update` installs one with a backup that comes back on its own if anything goes wrong. Only numbered releases are installed, each checked against its published fingerprint ([RELEASES.json](RELEASES.json)). What changed: [CHANGES.md](CHANGES.md).

Venus is started by Anamorph Labs and grows with the people who use it: see
[How ideas become Venus features](CONTRIBUTING.md). Ideas are welcome from anyone
(ask your language model to run `alvenus suggest`); code is never added directly, every
proposal is scanned, and Anamorph Labs builds the good ones and credits you.

## Cut your own footage

Give it your script and your raw footage (one long recording or a folder of clips);
it finds each take, works out which script line it is, picks the best take per line
and cuts the video.

```sh
alvenus doctor                          # checks FFmpeg, packages and models
python examples/fakeshoot.py night2 examples/out   # fake test shoot: 5 clip files (needs FFmpeg with Flite)
alvenus cut --script examples/night2/script.txt \
  --takes examples/out/clips --out examples/out/cut.mp4 --captions
# the first run stops with the plan (which take for each line); say yes, then cut:
alvenus approve examples/out/cut.plan.json --by "your name"
alvenus cut --plan examples/out/cut.plan.json
```

By hand instead of the installer: `pip install .` (Python 3.10+ and [FFmpeg](https://ffmpeg.org/download.html)),
then `alvenus fetch-models` (a one-time ~1.5 GB download of Whisper small.en; `--small` for a lighter one).

Next to the MP4 you get:

- `cut.xml`: the edit, for Premiere Pro (File > Import) or DaVinci Resolve (File >
  Import > Timeline). The media is already linked, the takes Venus did not use sit
  on switched-off tracks above each line (swapping is a toggle), and a marker on
  each line says which take was picked and why. `cut.edl` is the plain fallback.
- `cut.srt`: captions, one per script line.
- `cut.notes.md`: the second reader's notes: what to reshoot, what to check, close calls.
- `cut.decisions.json`: for every line, every take that was heard, what Whisper
  heard, and why one was chosen.

Study a reference video to match its style: `alvenus study reference.mp4` measures
its shape, cut rhythm, pace, pauses and loudness and suggests settings. Give it a
folder of about five of one kind and it learns a style pack of your own:
`alvenus study refs/ --as my-vox`, then `--preset my-vox` (or `--style my-vox`). Its
colour grade is fitted to each of your clips, so they land on the references' look.

Cut it like those references, part by part: `alvenus read ref1.mp4 ref2.mp4` reads
each one shot by shot (every cut to the frame, flashes, negatives, drawings, dots,
a small subject on a plain colour, what's in each shot, the beat, and the parts of
the clip in plain words, with a picture of every shot). A recipe then takes the
parts you want ("the first 5 seconds of ref 2, the ending of ref 1, ref 1's
colour"), and `alvenus blend recipe.json --clips mine/ --music song.mp3 --out reel.mp4`
cuts your clips to it on your song's beat. It shows a sheet of each reference
shot above yours before anything is rendered.

Ask your footage: `alvenus find "someone laughing" clips/` finds the moments that
match, with times and a picture of them, using a free model on your computer.

Thumbnails: Venus asks before it designs. Your AI goes through a short thumbnail
brief with you (`alvenus thumbnail --new-brief thumb.brief.json video.mp4`): what
the video is, where it's posted, the feeling, the words, the picture, your taste
in design and thumbnails you like. Once you agree, `alvenus thumbnail --brief
thumb.brief.json --out thumb.jpg` designs three options from your answers, in your
brand, each checked at the size people see it in a feed, and says which answer led
to each choice. Give it thumbnails you like (`--learn refs/ --as my-style`) and it
learns their style.

Phone footage works as it comes: sideways-stored portrait video, HEVC `.mov`,
60 fps and variable frame rate.

Steer it with `--aspect 9:16` (or 16:9, 1:1, 4:5), `--resolution 4k` (true 4K,
drawn at that size, not enlarged), `--pick 2=5` (use take 5 for
line 2), `--pick 4=none` (drop line 4), `--max-pause` / `--keep-pauses`,
`--beat 0.25` (breath between lines), `--scene-beat 0.9` (longer breath where the
script has a blank line), `--no-punch-in`.

Finishing touches: `--broll 3=market.mp4@4.5` lays a cutaway shot over line 3
(from 4.5 s into the file) while the voice keeps playing; `--music song.mp3` plays
music under the cut that dips whenever someone speaks (`--music-lufs` sets how
loud it is between lines); `--title "..."` shows a title over the opening seconds;
`--end-card "..."` adds a closing card. `--broll-dir shots/` picks cutaways by
itself: it matches each clip's file name (and any `tags` you add in that folder's
`broll.json` from `alvenus scan`) to the words of each line, keeps the first and
last lines on the speaker, and uses at most one line in two. Its picks are written
into the plan, so you can change them. Captions always stay on top. The `.edl`
holds the main cut only, not the B-roll or music.

Explainer data: `--stat "4=112|clocks repaired this year"` turns line 4 into a
big number that counts up; `--chart "2=Fruit 4, Lamps 7, Books 5|What the stalls sell"`
turns line 2 into a bar chart whose bars grow one by one, the tallest in the accent
colour.

Sound: the voice gets a studio treatment by default (`--voice studio`: room hiss
lifted out, harsh "s" sounds softened, a little warmth, even loudness; `clean` does
the cleanup only, `off` leaves it as recorded). Soft whooshes and pops, made by
Venus itself, sit under whip/slide/zoom transitions and under graphics as they land
(`--no-sfx` for none). With `--music`, scene changes slide onto the music's beat by
lengthening the quiet breath before them, never by moving speech
(`--no-beat-sync` to keep them where they are).

More explainer graphics: `--line-chart "3=2019 4, 2021 6, 2023 11|Stalls per night"`
draws a line across the screen point by point; `--quote "4=Mara Ilić"` shows a line as
a pull-quote card; `--progress` adds a thin bar along the bottom that fills as the
video plays. `--push-in 5` leans the camera slowly in across line 5 (highlighted lines
get one by themselves; `--no-push-in` for none).

Every format at once: `--formats 9:16,16:9,1:1` makes `out-9x16.mp4`, `out-16x9.mp4`
and `out-1x1.mp4` in one go (listening happens once). Each cut also gets a thumbnail,
`.thumb.jpg`: a strong frame of the speaker with the title set big.

The look: `--captions` are animated by default: short phrases, each word lights
up in the accent colour as it is said (`--caption-style classic` for one plain
line). `--look warm|cool|film|punchy|mono` grades speaker and B-roll alike;
`--accent "#FFD23F"` sets the highlight colour. Titles and end cards are
motion-designed (letters track in, an accent bar draws out underneath; the end
card sits on the last frame, blurred). Text uses the bundled Inter fonts (SIL Open
Font License, see `alvenus/fonts/OFL.txt`), so cuts look the same on every computer.

`alvenus scan broll/` looks through a folder of cutaway clips and makes a contact
sheet with times, so you (or your language model) can choose shots. Every cut starts from a
`.plan.json` holding every choice. Venus cuts only once you have said yes to it
(`alvenus approve cut.plan.json --by NAME`, then `alvenus cut --plan cut.plan.json`); edit it and approve again to change the cut.
What was heard is remembered, so re-cuts skip listening (`--fresh-listen` to redo it).
Style packs: `alvenus presets` lists them; `--preset reels-punchy`,
`cinematic-doc`, `explainer`, `podcast-clip`, `calm-story`, `editorial`, `dreamy` or
`hype` sets shape, pacing, captions, look, colour, title animation and transitions in
one go (anything you type still wins). The same word works for `montage --style` and
`make --style`.
`--transition dip|crossfade|zoom|whip|flash|slide|blur|circle|ink|leak|glitch` sets how
a new scene comes in after a blank line in the script. `--title-style
track|reveal|type|block|stamp` sets how the title and end card animate in.

Self-review: every cut, montage and storyboard video is watched once more before
it is handed over: text on screen long enough to read and readable against what
is behind it, no stray black, no rapid flashing (a seizure risk), sound and picture
in step, no dead silence, no text running off the frame, no lone shot too quick to
see, cuts that stay on the beat, and (with a brand kit) no colour outside the kit. Findings go in
`.notes.md`; `alvenus review VIDEO` runs it on any video. For storyboard videos
and music edits Venus also fixes what it can by itself (a longer scene for text
that needs it, a darker picture behind faint text, a dissolve instead of a
flashing cut, calmer shots where a music edit flashes too much) and builds again;
the fixed storyboard is saved beside the video (`--no-fix` to only report).

Brand kit first: `alvenus brand set --colour ivory=#F4EFE6 --colour ink=#151515 ...
--background ivory --text ink --accent ...` and every video takes its colours from the kit;
the story check flags any other colour, and `alvenus brand check VIDEO` finds them in a
finished video. Music under a voice sits well below it and moves only in the gaps between
phrases, never on a word (`alvenus listen song.mp3 --voice voice.wav` shows the song's
tempo, sections, hits and stops, and where the voice speaks). In a story, scenes can say who
is in each picture (`"cast"`), and `alvenus cast` checks each person and object looks the
same throughout.

The mix is measured, not assumed: every spoken line is checked against the music under it,
and the music goes further down wherever the voice is less than 10 dB clear. Sound effects
are fewer and varied (never stacked, never the same sound copied), and each is lifted until
it is heard. A song shorter than the video repeats on a bar line with a short blend. Captions
are short cards of 2 to 6 words that follow the voice; each card sits where the picture under
it leaves room (calm areas, away from skin tones), moves when the shot changes, and stays
clear of the app's buttons and caption area on tall videos. Your own fonts go in the brand kit
(`alvenus brand set ... --heading-font FILE --body-font FILE`). The checks also flag the same
shot used twice close together, a picture that doesn't show what is said over it (`alvenus fit`),
and any change to a part you already approved, so a fix changes only what you asked for.
How-to videos (`"kind": "how-to"`) get a camera that follows the cursor and typing on screen
recordings, steps that slide on, a clear label for another way to do a step, and checks for
mock-ups and for skipping the viewer's real path to a page.

Drafts: add `--draft` to `cut`, `montage` or `make` for a quick look at a third of
the size with the fastest settings. Every
render also writes `.sheet.jpg`, one page with a labelled frame from each scene.

Backgrounds: storyboard scenes without footage (titles, text, numbers, charts,
timelines, quotes) are drawn on a living background made by Venus itself:
`"background": "aurora" | "orbs" | "grid" | "ink" | "spotlight" | "dark"` for the
whole video or per scene, tinted from the accent colour; each style pack picks one.

Explainer graphics: `--lower-third "1=Mara Ilić|Night baker"` (animated name tag),
`--card 4` (line 4 as a full-screen kinetic text card, words appearing as they are
said), `--highlight "3=broken clocks"` (a marker highlight behind those words).

Clean-up and framing: filler sounds ("um", "uh") inside the chosen takes are cut
out (`--keep-fillers` to leave them). Wide footage going into a taller frame
follows the speaker instead of cropping the centre (`--reframe blur` fits it whole
on a blurred copy instead). Clips are rendered one at a time, so memory stays flat
on long shoots (a 4.5-minute, 72-take test shoot cuts in under 3 minutes once heard).

Use `--model base.en` for a faster but less careful listen (~290 MB, about 2.5x faster).

## Music edits and videos from an idea

`alvenus montage --clips shots/ --music song.mp3 --out reel.mp4` cuts a folder of
clips to a song: every cut on a beat, calm shots with slow push-ins in the quiet
parts, short shots that kick on each beat in the loud parts, and the strongest
movement with a flash and a speed ramp on the drop. The first run writes the shot list,
`reel.montage.json`, and a sheet of every shot, `reel.plan.jpg`, and makes no video yet: look,
edit if you like, then `alvenus approve reel.montage.json --by NAME` and
`alvenus montage --plan reel.montage.json`.

Creative edits: `alvenus montage --clips shots/ --music song.mp3 --out reel.mp4
--style creative-edit` makes the surreal fast reel: a cut every half beat,
silhouettes and glowing figures, light strobes, bursts and lightning, photos
flickering with their sketch or blueprint, cut-outs on flipping colours, and an
ending that turns to dots. Pictures (generated images, photos) work as clips. One clip
at a time: `alvenus fx clip.mp4 --fx silhouette --out x.mp4` (`alvenus fx --list`
shows all 31 effects, including `pulse-dots` for staggered breathing dots). `alvenus cutout clip.mp4 --out subject.mov` lifts a person
or object off the background for any editor. The cut-out models are free
(U-2-Net and MODNet, Apache-2.0), fetched once, and run on your computer.

The RAPID cut (`--style rapid`, or `--rapid`): each pose of the subject (frozen
or moving frame-by-frame with `live=1`) sits in front while other clips flip
behind it a frame or two at a time, through a strip,
slash, sweeping diagonal, sliding or growing band, rotating rectangle, circle
(centred or anchored) or boxes that grow and shrink, with light motion blur
on the fast background flips (`bg_crop` to crop out corner watermarks), stepped
white outlines (with per-shot `into_steps`, `into_hold`, `into_frames` and
`into_lead` to lead in over live outgoing frames and land full on the hit) or a
clean diamond wipe between poses, composited pre-approval
plan stills, shot-level `keep_audio` (ducking music under spoken dialogue),
native `venus:endcard` lockup cards, and a calm ending. `--turn 90` turns wide
clips to fill a tall frame. It flashes a great deal: add a flashing-lights
warning when you post it.

`alvenus make storyboard.json --out video.mp4` builds a video scene by scene from
a storyboard your language model writes from your idea: clips, images, titles, kinetic text,
counting numbers, bar and line charts, timelines, quotes, maps with pins and
routes, and side-by-side comparisons, cut on the music's beat.
`alvenus make --example sb.json` writes one with every kind of scene, and
`alvenus make --template explainer|story|list|ad sb.json` writes a starter in one
of four proven shapes, each opening on a hook inside the first two seconds.
Storyboards also have lists that build point by point, side-by-side comparisons,
and callouts (a ring, a line and a label pointing at something in a clip).
Scenes without footage move like a filmed shot: the type drifts slowly over a
background that moves less, for depth (`"camera": false` to keep them still).
Change one scene and build again: only what changed is redrawn (kept in
`.venus-cache` beside the video). `--scene 3` builds one scene alone;
`--versions` builds three quick drafts side by side with the reason for each; and
`video.why.md` says why every scene is as long as it is.

`alvenus nodes init storyboard.json` turns a storyboard into a node file: the same
video as named nodes (`scene3.words`, `scene3.picture`, `scene5.in`...), so you and
your language model can say exactly what to change (`alvenus nodes set FILE scene3.words.size=1.3`),
lock the parts you like so nothing touches them, share settings between scenes
with style nodes, and rebuild only what changed. `alvenus nodes view FILE` draws
the node map as a page, with a frame of every scene.

More explainer graphics for talking-head cuts: `--map "3=city.png|0.3,0.6 Old port;
0.7,0.4 Market"`, `--timeline "2=1990 First stall, 2024 500 stalls|How it grew"`,
`--kinetic "5=lose, track"`.

## What's new in Venus 0.9.0

- **Faster renders (`alvenus guide speed`)**
  - **Shared 2 GiB LRU scene cache**: rendered scenes live in a shared cache across builds so unchanged scenes are reused and oldest unused entries are evicted automatically (`VENUS_CACHE_MB=2048`, or `VENUS_CACHE_MB=0` to disable).
  - **Hardware H.264 acceleration (`--hw auto|off`)**: probes `h264_videotoolbox`, `h264_nvenc`, `h264_qsv` and `h264_vaapi` automatically on `cut`, `montage`, `fx`, `stills`, `terminal`, `make` and `blend`, falling back seamlessly to `libx264` if hardware encode is unavailable. `alvenus doctor` prints the active hardware encoder.
  - **Inline end marks, single-pass modifiers and parallel builds**: end marks composite inline in the final `finish` and `montage` passes, frame modifiers run in a single decode/encode pass, scenes render in parallel with deduplication, and contrast sampling batches frames across all events.

- **Motion physics (`alvenus guide motion`)**
  - **Spring presets and easing curves (`"easing"`)**: closed-form damped spring presets (`spring`, `snappy`, `bouncy`, `gentle`, `heavy`), CSS `cubic-bezier(x1,y1,x2,y2)`, and named curves (`linear`, `ease`, `ease_in`, `ease_out`, `ease_in_out`, `in_quad`..`back_in_out`) drive push-ins, `flow` camera moves, stamps, strikes, notes, card drops and archive parallax.
  - **`swish` transition & shutter blur**: use `"transition": "swish"` for an eased whip slide with midpoint horizontal blur; set `"shutter_angle"` (`0..360`, e.g. `180`) and `"motion_samples"` (`1..16`) for temporal motion blur with sub-pixel compositing.

- **Multi-track NLE export & stems (`alvenus guide nle`)**
  - `--export-timeline otio|fcpxml|xml|edl|all` on `cut`, `montage`, `blend` and `make` writes OpenTimelineIO (`.otio`), Final Cut Pro XML v1.10 (`.fcpxml`), FCP7 XMEML v5 (`.xml`) and CMX3600 EDL (`.edl`) with separate video, overlay, voice, music and SFX tracks plus markers, proper stream probing, transition overlaps and freeze holds (`M2` / time-remap).
  - `--export-stems` writes `voice.wav`, `music.wav`, `sfx.wav` (48 kHz stereo PCM) and alpha `overlays.mov` (`prores_ks` 4444 with `qtrle` fallback) into `<out>.stems/`.

- **2x SSAA Charts, Bento KPIs & Code scenes (`alvenus guide graphics`)**
  - **Charts (`"type": "chart"`)**: set `"chart_type"` to `bar`, `horizontal`, `grouped`, `stacked`, `donut`, `pie` or `area`, supplying either `"bars"` (`[[label, value], ...]`) or `"series"` + `"labels"`.
  - **Bento KPI grids (`"type": "bento"`)**: `"cards": [{"label", "value", "delta"?, "note"?, "span"?, "highlight"?, "sparkline"?}]` with staggered spring entrances and animated count-up.
  - **Code scenes (`"type": "code"`)**: syntax-highlighted scenes with `"code"`, `"language"`, `"mode"` (`reveal`, `type`, `focus`, `diff`), `"chrome"` (`window`, `terminal`, `minimal`, `none`), `"theme"` (`dark`, `light`, `midnight`, `paper`), `"focus"` and timed `"steps"`.
  - Final renders draw at 2x supersampled quality (LANCZOS-downscaled); `alvenus stills` renders at 1x and never touches or pollutes the final cache.

- **Strict schemas, structured `--json` and offline guides (`alvenus guide schemas`)**
  - `alvenus schema` and `alvenus schema --validate FILE [--kind KIND] --json` catch unknown keys with fuzzy suggestions across storyboards, briefs, brand kits, cut plans, montage plans and recipes.
  - Pass `--json` on commands for machine-readable results and structured JSON error payloads (`{"ok": false, "error": {...}}`).
  - `alvenus guide` lists offline topics and `alvenus guide <topic>` opens one (including `alvenus guide how-to`).

- **Format-preserving colour grading (`alvenus grade`, `alvenus guide grade`)**
  - Grades an existing video file directly with `--exposure`, `--gamma`/`--midtones`, `--lift`/`--blacks`, `--highlights`/`--gain`, and `--saturation`.
  - Measures brightness first (`--measure-only` to inspect only), builds a before/after contact sheet (`<out>.grade.jpg`) of representative dark, mid and bright scenes (or custom `--at D,M,B`), writes `<out>.grade.json`, and stops for `alvenus approve <out>.grade.json --by NAME` before rendering.
  - Grades in 16-bit RGB while keeping the exact source codec and profile (including ProRes 422 HQ), bit depth and pixel format (e.g. `yuv422p10le`), colour metadata, frame rate, resolution, timecode and untouched audio stream (`-c:a copy`). Refuses explicitly if the source format cannot be preserved—never silently falling back to H.264/AAC.

## How it decides

1. **Find takes**: split each file at pauses (FFmpeg `silencedetect`). Files are
   read in name order, which for phones and cameras is shooting order.
2. **Hear them**: transcribe each take with Whisper, run locally with onnxruntime.
3. **Match**: if a take restarts mid-line without a pause ("She starts the... She
   starts the ovens"), keep only the last full attempt. Compare each take's words with every script line. Takes that match
   nothing (chatter like "sorry, again") are left out. Takes that start a line and
   stop are marked as false starts. Two pieces split by a pause mid-line are
   joined back into one take when together they match the line clearly better.
4. **Choose** per line: not cut off at the edge of its clip > says the line
   exactly > closest wording > fewer "um"s > better delivery (not quiet, rushed,
   flat, trailing off or distorted, measured from the sound) > no hidden hesitation (same words but
   noticeably slower) > the later take. Pickup shots recorded out of order are fine.
5. **Cut**: trim each chosen take with a little breathing room; pauses inside a
   take longer than 0.6 s are shortened (`--keep-pauses` turns this off); clips
   of different shapes (say a vertical phone clip) sit on a blurred copy of
   themselves in one 16:9 frame. Editing craft: two lines in a row from the same
   shot alternate with a gentle 12% punch-in so the cut doesn't jump; breathing
   room never reaches into a neighbouring take; a blank line in the script marks
   a scene break and gets a longer breath (holding the last frame if the footage
   runs out); a quiet stretch of the room is looped under the whole cut so the
   sound never drops to dead silence; short audio fades; loudness levelled to
   -16 LUFS; H.264/AAC MP4.

## Parts and licences

| Part | Licence | How we use it |
|---|---|---|
| Our code | Business Source License 1.1 (becomes MIT after four years) | this repo |
| FFmpeg | LGPL/GPL | separate program the user installs |
| Whisper small.en / base.en weights (OpenAI), ONNX export by onnx-community | MIT | downloaded by the user at first run |
| CLIP ViT-B/32 weights (OpenAI), ONNX export by Xenova | MIT | footage search; downloaded by the user on first use |
| onnxruntime, numpy, Pillow | MIT, BSD, MIT-CMU | pip packages |
| Flite (test voice only, inside FFmpeg) | BSD-style | only for making test takes |

## Licence

Venus is free to use for anything, including paid client work, and the videos
you make are yours. What you may not do is sell Venus itself, or offer it to
others as a hosted or paid video service. That is the
[Business Source License 1.1](LICENSE); each version becomes MIT four years after
it is published. Versions published before 24 November 2026 stay under MIT.

The names "Venus" and "Anamorph Labs" and their logos are not covered by any
licence: see [TRADEMARKS.md](TRADEMARKS.md). A fork needs its own name and logo.

