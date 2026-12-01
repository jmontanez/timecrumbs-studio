# timecrumbs-studio

Builds long-form, calm night-time history videos for the Timecrumbs YouTube channel.

## How it works

1. Each video lives in `episodes/<slug>/episode.json`: the narration lines (MP3 links from the vidIQ voiceover in Jason's cloned voice), the story each line belongs to, and search terms for pictures.
2. Pushing a change to an `episode.json` starts the **Render episode** GitHub Action (or run it by hand from the Actions tab).
3. `scripts/render.py` then:
   - slows the narration slightly and adds pauses between sentences and stories,
   - finds free-license pictures on Wikimedia Commons and gives each a slow zoom or pan, with a new picture every ~8 seconds and soft crossfades,
   - adds a title card at the start of each story,
   - lays a quiet synthesized ambient pad under the voice (nothing for Content ID to match),
   - writes `final.mp4`, chapter timestamps, picture credits and contact sheets.
4. The results are attached to a GitHub Release named `<slug>-r<run number>`.

Picture credits in `credits.txt` go in the YouTube description (some Commons pictures require attribution).
