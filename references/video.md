# Reviewing video with GPT-6.3 Astra

## Choose the media route

Check the user's answer before a media call. A local file path passed to a service can upload the original even if the request asks for a few seconds. A cursor, recording reference or temporary URL belongs to the current session. Keep it out of published files.

| Agreement | How to inspect |
| --- | --- |
| Local | Use FFmpeg, local ASR and local readers. Use a genuinely local visual processor if available. Keep raw media and derived images, including illustrated PDF renders, out of remote image and video calls. Report any remaining visual checks. |
| Selected clips | Cut a short physical file on disk first. Pass only that file or a permitted selected frame. Never pass the original path to get metadata. Avoid reconstructing the whole recording through serial clips. |
| Full recording | Reuse the approved recording reference across windows. If the host cannot read the codec or size, prepare local excerpts and keep an original-time map. |

With the Video Understanding tool, use an existing upload pointer directly when supplied and authorized. For a permitted local file call `get_metadata` once and use its returned `source_ref` for `video_view`. Never manufacture a reference. The start is inclusive and the end exclusive, in seconds **of that file**. Request frames and audio together when useful and supported. For a paged result copy `next_cursor` and keep every other argument unchanged. Follow all pages, even if the first already contains every frame. Verify audio coverage using the returned sample ranges and sample rate. A later page may contain only the end of the dialogue. Retrieve missing audio alone if necessary. A missing track, a tool failure and an inaudible phrase need different notes.

For an approved local excerpt, this command decodes the selected interval, re-encodes a video track and optional audio, and writes a local MP4, metadata and log. It makes no network call.

```sh
python /skill/scripts/digest.py --work /run clip --start 3510 --end 3535
```

Check the output duration, track choice and first and last moments before use. If multiple tracks matter, inspect them separately with local tools and retain their offsets. Choose an interval that excludes unrelated private content. A display at 4.2 seconds within this clip corresponds approximately to 3514.2 seconds in the recording. Verify the source frame and its presentation timestamp (PTS) for publication. Sample-grid times from a viewer are approximate. Apply the offset once.

## Three levels of inspection

1. **Overview.** Spread sparse frames across the full duration, including the end. Use roughly 8–12 readable thumbnails per overview window. For windows over five minutes, stay at or below 0.2 fps. With clips-only consent, do the overview locally. Combine time sampling, local scene candidates and transcript cues. Revisit quiet screen activity and unexplained visual transitions. A scene detector can miss a single changed digit.
2. **Explanation.** Follow the speech together with the screen in relevant intervals. For "here", "this option" or "now it works", find the object, prior state, action and first stable result. Include the sentence on either side. Track a quiet interruption to its answer even if the lecture resumes later. For a speaker-only discussion prioritize hearing the wording. Inspect the full transcript in bounded passages regardless of the overview.
3. **Detail.** Increase fps briefly around a transient result, switch to high resolution for text or inspect a small region of the original. Recheck an unclear term or negation against audio and the attachment. Record what was actually observed, which claim it supports and where. Attribute a spoken value and a different displayed value separately.

A slide can remain on screen while the speaker tells a separate story or answers an unrelated question. Cite only the evidence that supports each claim. For interface changes check just inside both ends of a demonstration and on either side of the action. A regular sampling grid can miss an empty state, a new tab or a short result. Read the setting at higher resolution and compare the affected display with its previous state. Keep example settings separate from recommendations.

For long recordings use a full timed local transcript plus focused GPT audiovisual checks by default when authorized. Reuse local frame times, review suspect speech in short audio windows and keep video detail for changes that need it. If the evidence is equally good, choose the lower-cost route. A direct tool path must still preserve a timed transcript, coverage and source locations. Keep only the precision the tool actually gives. Stop repeated inspections when additional evidence is unlikely to resolve the question. Record the unresolved detail and its effect.

## Choose a figure

Use a matched attachment rendering for a static slide if clearer. Record both slide/page and display time. Use actual frames for live actions, pointer position, progressive reveals and differences between the deck and the screen. Do not redraw or synthesize missing evidence.

```sh
python /skill/scripts/digest.py --work /run frames --at 3510.5 3513.2 3516 --width 1200
python /skill/scripts/digest.py --work /run crop evidence/frames/HASH.json --box 320 180 900 440 --width 1600
```

The box uses original pixels, left, top, width and height. Inspect the full-resolution original before selecting coordinates. Keep enough labels and axes to make the enlarged region meaningful. Keep the original and the crop record. Resizing cannot recover unreadable details. Prefer a contextual view and a focused result when one screenshot cannot serve both purposes. Check the figure at its actual size in the PDF, including the caption and its neighboring paragraph. Inspect for private information before selecting any screenshot.
