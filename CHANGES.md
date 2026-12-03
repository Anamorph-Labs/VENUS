# What's new in Venus

Each release, newest first, in plain words. `alvenus update --check` reads this file,
so keep the heading shape: `## VERSION (DATE)` and one `-` line per change.

## Coming in the next release
- No video before your yes, for every kind: `cut`, `montage` and `blend` now stop with their plan first (the take for each line; a sheet with a frame of every shot) and render only after `alvenus approve PLAN --by NAME`, the same as `make`. A changed plan needs a new yes.
- Studio (in preview) answers only its own page: a request from any other website open in the same browser, or from a website name pointed at your computer, is refused.
- True 4K: `--resolution 4k` on `cut`, `montage`, `make` and `blend` (or `"resolution": "4k"` in a storyboard) draws every word, line, chart, drawing and texture at 3840 x 2160 (2160 x 3840 tall), laid out exactly as the 1080p video, and saves it with room for the extra detail. It is not a 1080p video enlarged. Venus names any clip or photo smaller than 4K, which stays as sharp as it was shot.
- Thumbnails start from a brief: Venus draws nothing until your AI has asked you what the video is, where it's posted, the feeling, the words, the picture, your design taste and thumbnails you like, said it back and had your yes (`alvenus thumbnail --new-brief`, then `--brief`). It designs from your answers (shape, light or dark, type, colour, calm or busy, what to keep out) and the notes say which answer led to each choice.
- `alvenus thumbnail` designs three different thumbnail options from a video or picture in your brand, each checked at the size people see it in a feed. Nothing is fixed to one look: 17 design settings to mix, 10 ready styles picked by the kind of video and by what you picked before, styles learned from your own reference thumbnails (`--learn refs/ --as NAME`), and your own fonts.
- Narration is calm by default: the AI guide asks for a calm, natural read at a good pace whenever it writes a voice script or directions, with a ready direction in `alvenus about --json` (`voice_direction`); emotion and drama only when the creator asks.
- Venus waits for a clear ask: `alvenus storyboard` lays out nothing until the brief lists the references (each read shot by shot) or "none", the AI's understanding said back to the creator, and the creator's own yes to it.
- `alvenus about` lists what this Venus can do and can't, and the AI guide now opens with what Venus is and how an AI should speak for it: check before promising, do only what was asked, and say plainly whose step a mistake was.
- The story check flags an animation move used twice in one video (the same push-in, pan, reveal or named move such as a map tilt) and suggests moves the video hasn't used yet.
- Step labels, results and card pills never sit on readable text: each goes where the screen is calm at every moment it shows (zooms and scrolls included), or gets a soft band behind it when there is nowhere calm.
- How-tos: each step can end on its result (a tick and a word, held for a second), things the viewer needs are explained, and the story check asks for the live pages to be checked again before a render.
- A stand-in AI chat that reads as a chat: a message box, the question typed and sent, typing dots and the reply appearing word by word.
- The check measures screen captures against the video's light or dark look and says when one should be captured in the other mode.
- `alvenus stills --changed` draws only the scenes that changed, and approval waits until they have been seen.
- `"sound_lift"` (`--sound-lift`) boosts the sound already there (level, low end, room, width) and never adds new sounds.
- Short caption cards stay until their last word has landed and been read.
- Two pages in a row hand over smoothly: the picture card glides into its new place as it turns into the next picture, and the camera carries on instead of starting over (`"page_moves": "cut"` keeps the old way).
- Accent words can be drawn in ivory serif italic (`"accent_words"`), so they read on dark footage while tags and blocks keep the brand colour.
- `"brand": true` now uses your saved kit (it was quietly ignored), so a style pack's own accent no longer replaces yours.
- Pages have soft sounds: air as a card slides in, a light pop as the words land, a pencil tick as a note draws, a soft thud under a big word.
- Music under a long stretch of talking stays at one low, steady level: it no longer jumps up between lines, and it never fades out completely.
- A photo on a screen, card or pinned panel can grow into the next shot: the camera pushes into it and the cut is invisible (`"grow"`, only on scenes that ask for it).
- Story films flow instead of reading as a slideshow: one camera carries across the cuts at the same speed and direction, each next shot framed where the eye already is, and the story check warns when a story is mostly stills or jumps between people with nothing linking them.
- Pin a screen, card or keyboard onto a table or wall in your shot: laid in perspective and lit by the light already there, so it looks printed on it (`"pin"`).
- A page of cards without its own words no longer shows a stray word.
- Pages look like a designed film: photos tilted like prints (sepia when you ask), screens kept sharp, a second window with a hand-drawn arrow, a small label on the card, a doodle by the note, a huge italic "x2", and words on cards joined by a "+".
- Pages move like a designed film: words land as the voice says them, pages meet with a clean move instead of a dissolve, and a gentle camera looks at what is circled or stamped.
- Titles over footage take the page's serif in a video of pages, and shrink into the next page's card.
- A clip that would open on a stray frame of the shot before now starts at the cut.
- `alvenus stills` also makes a short moving preview of each scene.
- A plain cut followed by a blend no longer stops a build.
- `alvenus stills`: a finished still of every scene and one sheet, before anything is made.
- A light editorial page: serif words with one stressed word in the accent colour, a small label, and the picture as a card with a soft shadow.
- Prints that drop onto the page on the beat and pile up.
- A plain cut on any one scene, cropping a picture or clip, a font per scene, and music that cuts dead at a chosen moment.
- Terminal clips hide private text: the home folder, the account and computer names, and anything you name.
- Terminal recordings become sharp video clips: `alvenus terminal` reads a Mac `script -r` recording, an asciinema file or a Linux `script --timing` pair and draws the terminal at its real timing, long waits cut short.
- Installing Venus no longer prints licence warnings.
- Stamps, words crossed out and rewritten, and hand-drawn notes (underlines, circles, arrows) over any scene.
- A still print scanned by a line of light that lifts into a full-screen moving shot; a clip as a tilted card beside its words, shrinking in from full screen.
- Stills come alive: rain, snow, mist, drifting clouds, moving water and a slow 3D camera move.
- Light-trail cuts (`"transition": "trail"`), and music that starts muffled and opens out at the moment you choose (`"music_open"`).
- Venus never tells you how long something will take: it says what it is doing, and when it is done.
- Captions in time with the voice: in a video with a voiceover, each caption word appears when it is said (exactly, when you give word times with `"voice_words"`).
- A clean mix, measured on every line: the voice always sits at least 10 dB over the music, and Venus says how close the closest line came (`--voice-gap`, 0 to switch it off).
- Sound effects: fewer and varied. Never two stacked together, a sound used again is slightly retuned, and quiet ones are lifted until they're heard.
- A song shorter than the video now repeats on a bar line with a short blend, instead of jumping back to its start.
- Captions are short cards of 2 to 6 words that follow the voice, never leaving one word alone (`--caption-words` to choose).
- Each caption card sits where the picture leaves room, away from faces and busy detail, and moves when the shot changes (`--fixed-captions` to keep it at the bottom). On tall videos it stays clear of the app's buttons and caption area.
- Your own fonts in the brand kit, used for every title, caption, label and chart (`alvenus brand set --heading-font FILE --body-font FILE`).
- New checks: the same shot used twice close together, a picture that may not show what is said over it (`alvenus fit`), and captions that aren't clean (alone words, uneven rows, outside the safe area).
- What you approved stays as it was: a fix changes only what you asked for, and Venus lists every other change to an approved part.
- How-to videos: a camera that follows the cursor and typing on screen recordings, steps that slide on, a clear label for another way to do a step, and checks for mock-ups and for skipping the viewer's real path.
- A clip that ends before its scene does now holds its last frame instead of cutting the video short.
- Start by talking to your AI: open it in the Venus folder and tell it the video you want. Venus's visual editor (Studio) is resting in preview for now.
- Stack captions: the small rows hug the big word and stay within its width, and the row above and the row below can each be moved on their own.
- A new caption look, "stack": one big word with the rest of the line in small bold type above or below it, all on one edge (`caption_style: stack`, `caption_big` to choose the big word).

## 0.9.0 (24 Nov 2026)
- Trailers: credit words that slam in huge over old newsprint or red paint, settle small and are wiped off by a brush stroke, and a date card over red smoke, with booms, risers and a deep braam (`make --template trailer`).
- Video essays: a key word whose letters scramble and glitch before landing on what it really means (TAXES becomes F€$Y£).
- Interviews: big red words on the wall behind the speaker, who stays in front (`cut --behind`), plus two caption looks: one small [word] at a time, or the key word in large gold serif.
- Data explainers: a second line to compare, a shaded slope with its question, notes pinned to points, and a map pin that keeps pulsing.
- The wide band: your film as a thin cinematic strip across black, even on a vertical video, with words spread across it and a closing card.
- A free sound-effects pack: 11 sounds made by Venus, `alvenus sfx` writes them all as WAV files.
- Venus keeps itself up to date: `alvenus update` installs a new version with one yes, backs up the one you have, and puts it back on its own if anything goes wrong. Studio shows a note when a new version is ready.
- Pictures without footage: every scene can show a drawing in your video's own look, from 5,491 free icons (one icon, an icon with a badge, steps with arrows, one against the other) or 19 small drawn scenes (a city, a desk, the night sky...). Nothing is downloaded or generated by a paid AI.
- Describe your video in Studio: type the idea on the welcome page, Venus lays the story out at once, your AI writes each scene while you watch, and nothing is made until you press Render.
- Three directions for every idea: your look, the opposite energy and a tighter cut, each with frames and its story check, to pick from before anything is made (`alvenus directions`, or the 3 directions button in Studio).
- A sharper story check: does the hook pull you in, does any scene say two things, is the ending short and given time to land. The board opens with the story at a glance.
- The Venus craft guide (CRAFT.md): your AI reads a cut the way a good editor does, asks one question that unlocks the edit, points to the exact moment and lets you decide.
- The story check reads like an editor: the promise in one line, up to 3 better openings when the first 3 seconds are weak, an opening the ending never answers, "3 reasons" with only 2 given, cuts mid-sentence, a point made twice, the same shot held too long.
- Venus learns your taste on your computer: advice you keep setting aside goes quiet, openings come in the order you pick them (`alvenus taste`). Facts are always checked.
- Easier first steps: the installer ends with `alvenus studio`, and `alvenus` on its own shows where to start.
