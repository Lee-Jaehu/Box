---
name: 초성 게임
description: A real-time 초성 word game whose projector is a cobalt game-show stage and whose player laptops are cool paper.
colors:
  cobalt-950: "#0a1060"
  cobalt-800: "#1724b3"
  cobalt-700: "#1f30cf"
  cobalt-600: "#3044e6"
  cobalt-300: "#9aa6ff"
  cobalt-100: "#e3e7ff"
  cobalt-50: "#f1f3ff"
  stage-glow: "#2f42dd"
  stage-fg: "#ffffff"
  stage-fg-2: "#c9d0ff"
  stage-fg-3: "#b3bcff"
  stage-surface: "rgba(255, 255, 255, 0.07)"
  stage-surface-2: "rgba(255, 255, 255, 0.12)"
  stage-edge: "rgba(255, 255, 255, 0.16)"
  stage-collided: "rgba(255, 255, 255, 0.1)"
  stage-rejected: "rgba(255, 107, 94, 0.14)"
  stage-well: "rgba(10, 16, 96, 0.32)"
  gold: "#ffc83d"
  coral: "#ff6b5e"
  coral-ink: "#2a0703"
  coral-soft: "#ffb0a8"
  mint: "#3fd6a4"
  mint-ink: "#062a1e"
  mint-soft: "#8ff0cd"
  paper: "#f5f6fb"
  paper-raised: "#ffffff"
  ink: "#12163a"
  ink-2: "#464d78"
  ink-3: "#5f6690"
  placeholder: "#6b7299"
  line: "#dfe3f3"
  line-strong: "#c7cde6"
  dup-wash: "#eceef7"
  signal-red: "#c02a1d"
  urgent-red: "#d9362a"
  red-wash: "#ffe2df"
  amber-ink: "#8a5a00"
  amber-wash: "#fff4d1"
  green-ink: "#0d7350"
  green-wash: "#dcf6ec"
  avatar-ember: "#ff8a5b"
  avatar-jade: "#4fd1a5"
  avatar-sky: "#5ec8ff"
  avatar-lilac: "#b892ff"
  avatar-rose: "#ff7eb6"
  avatar-lime: "#a8e05f"
  avatar-ink: "#0d1236"
typography:
  display-stage:
    fontFamily: "SUIT, Pretendard, Apple SD Gothic Neo, Malgun Gothic, system-ui, sans-serif"
    fontSize: "clamp(200px, 68vh, 760px)"
    fontWeight: 900
    lineHeight: 0.9
    letterSpacing: "0.01em"
  display-paper:
    fontFamily: "SUIT, Pretendard, Apple SD Gothic Neo, Malgun Gothic, system-ui, sans-serif"
    fontSize: "clamp(88px, 20vw, 150px)"
    fontWeight: 900
    lineHeight: 1
    letterSpacing: "0.06em"
  numeral-countdown:
    fontFamily: "SUIT, Pretendard, Apple SD Gothic Neo, Malgun Gothic, system-ui, sans-serif"
    fontSize: "clamp(160px, 40vh, 420px)"
    fontWeight: 900
    lineHeight: 1
    fontFeature: "tnum"
  numeral-clock:
    fontFamily: "SUIT, Pretendard, Apple SD Gothic Neo, Malgun Gothic, system-ui, sans-serif"
    fontSize: "clamp(48px, 7vw, 96px)"
    fontWeight: 900
    lineHeight: 1
    letterSpacing: "-0.03em"
    fontFeature: "tnum"
  numeral-score:
    fontFamily: "SUIT, Pretendard, Apple SD Gothic Neo, Malgun Gothic, system-ui, sans-serif"
    fontSize: "52px"
    fontWeight: 900
    lineHeight: 1
    fontFeature: "tnum"
  headline:
    fontFamily: "SUIT, Pretendard, Apple SD Gothic Neo, Malgun Gothic, system-ui, sans-serif"
    fontSize: "clamp(36px, 4.4vw, 64px)"
    fontWeight: 800
    lineHeight: 1.2
    letterSpacing: "-0.035em"
  title:
    fontFamily: "SUIT, Pretendard, Apple SD Gothic Neo, Malgun Gothic, system-ui, sans-serif"
    fontSize: "clamp(30px, 3vw, 44px)"
    fontWeight: 800
    lineHeight: 1.2
    letterSpacing: "-0.025em"
  title-sm:
    fontFamily: "SUIT, Pretendard, Apple SD Gothic Neo, Malgun Gothic, system-ui, sans-serif"
    fontSize: "18px"
    fontWeight: 800
    lineHeight: 1.2
    letterSpacing: "-0.025em"
  name:
    fontFamily: "SUIT, Pretendard, Apple SD Gothic Neo, Malgun Gothic, system-ui, sans-serif"
    fontSize: "24px"
    fontWeight: 800
    lineHeight: 1.5
    letterSpacing: "-0.02em"
  body:
    fontFamily: "SUIT, Pretendard, Apple SD Gothic Neo, Malgun Gothic, system-ui, sans-serif"
    fontSize: "16px"
    fontWeight: 500
    lineHeight: 1.5
    letterSpacing: "-0.01em"
  label:
    fontFamily: "SUIT, Pretendard, Apple SD Gothic Neo, Malgun Gothic, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 700
    lineHeight: 1.5
    letterSpacing: "-0.01em"
  chip:
    fontFamily: "SUIT, Pretendard, Apple SD Gothic Neo, Malgun Gothic, system-ui, sans-serif"
    fontSize: "16px"
    fontWeight: 800
    lineHeight: 1.5
    letterSpacing: "-0.01em"
  button:
    fontFamily: "SUIT, Pretendard, Apple SD Gothic Neo, Malgun Gothic, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 700
    lineHeight: 1.5
    letterSpacing: "-0.01em"
  button-xl:
    fontFamily: "SUIT, Pretendard, Apple SD Gothic Neo, Malgun Gothic, system-ui, sans-serif"
    fontSize: "24px"
    fontWeight: 800
    lineHeight: 1.5
    letterSpacing: "-0.01em"
rounded:
  xs: "6px"
  sm: "10px"
  md: "12px"
  lg: "14px"
  xl: "18px"
  pill: "999px"
spacing:
  xs: "6px"
  sm: "8px"
  md: "12px"
  lg: "18px"
  xl: "28px"
  gutter-stage: "clamp(20px, 3vw, 40px)"
  gutter-paper: "clamp(16px, 4vw, 32px)"
  stage-top: "96px"
components:
  button-stage-primary:
    backgroundColor: "{colors.stage-fg}"
    textColor: "{colors.cobalt-950}"
    typography: "{typography.button}"
    rounded: "{rounded.md}"
    padding: "0 18px"
    height: "44px"
  button-stage-primary-hover:
    backgroundColor: "{colors.cobalt-50}"
  button-stage-ghost:
    backgroundColor: "{colors.stage-surface}"
    textColor: "{colors.stage-fg}"
    typography: "{typography.button}"
    rounded: "{rounded.md}"
    padding: "0 18px"
    height: "44px"
  button-stage-ghost-hover:
    backgroundColor: "{colors.stage-surface-2}"
  button-xl:
    typography: "{typography.button-xl}"
    rounded: "{rounded.xl}"
    padding: "0 40px"
    height: "72px"
  button-paper-primary:
    backgroundColor: "{colors.cobalt-700}"
    textColor: "{colors.paper-raised}"
    typography: "{typography.button}"
    rounded: "{rounded.md}"
    padding: "0 18px"
    height: "44px"
  button-paper-primary-hover:
    backgroundColor: "{colors.cobalt-600}"
  button-paper-quiet:
    backgroundColor: "{colors.paper-raised}"
    textColor: "{colors.ink}"
    typography: "{typography.button}"
    rounded: "{rounded.md}"
    padding: "0 18px"
    height: "44px"
  input:
    backgroundColor: "{colors.paper-raised}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "0 14px"
    height: "48px"
  composer:
    backgroundColor: "{colors.paper-raised}"
    textColor: "{colors.ink}"
    rounded: "{rounded.xl}"
    padding: "8px"
    height: "60px"
  chip-unique:
    backgroundColor: "{colors.gold}"
    textColor: "{colors.cobalt-950}"
    typography: "{typography.chip}"
    rounded: "{rounded.pill}"
    padding: "0 12px"
    height: "38px"
  chip-collided:
    backgroundColor: "{colors.stage-collided}"
    textColor: "{colors.stage-fg-2}"
    typography: "{typography.chip}"
    rounded: "{rounded.pill}"
    padding: "0 4px 0 12px"
    height: "38px"
  chip-rejected:
    backgroundColor: "{colors.stage-rejected}"
    textColor: "{colors.coral-soft}"
    typography: "{typography.chip}"
    rounded: "{rounded.pill}"
    padding: "0 12px"
    height: "38px"
  chip-paper-unique:
    backgroundColor: "{colors.cobalt-700}"
    textColor: "{colors.paper-raised}"
    rounded: "{rounded.pill}"
    padding: "0 14px"
    height: "38px"
  chip-paper-collided:
    backgroundColor: "{colors.dup-wash}"
    textColor: "{colors.ink-3}"
    rounded: "{rounded.pill}"
    padding: "0 14px"
    height: "38px"
  chip-paper-rejected:
    backgroundColor: "{colors.red-wash}"
    textColor: "{colors.signal-red}"
    rounded: "{rounded.pill}"
    padding: "0 14px"
    height: "38px"
  avatar:
    textColor: "{colors.avatar-ink}"
    rounded: "{rounded.pill}"
    size: "36px"
  room-key:
    backgroundColor: "{colors.stage-fg}"
    textColor: "{colors.cobalt-800}"
    rounded: "{rounded.lg}"
    width: "clamp(52px, 8vh, 96px)"
  status-pill:
    backgroundColor: "{colors.stage-surface}"
    textColor: "{colors.stage-fg-2}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    padding: "0 14px"
    height: "34px"
  panel-stage:
    backgroundColor: "{colors.stage-surface}"
    textColor: "{colors.stage-fg}"
    rounded: "{rounded.lg}"
    padding: "20px"
  card-paper:
    backgroundColor: "{colors.paper-raised}"
    textColor: "{colors.ink}"
    rounded: "{rounded.xl}"
    padding: "clamp(20px, 4vw, 32px)"
  time-band:
    backgroundColor: "{colors.stage-fg}"
    height: "16px"
  time-band-low:
    backgroundColor: "{colors.coral}"
---

# Design System: 초성 게임

## Overview

**Creative North Star: "The Glyph Takes the Stage"**

This is a game show in a meeting room. One surface is a saturated cobalt stage read from the back of the room through projector wash; the other is a sheet of cool paper on each player's laptop. Both speak in one heavy Korean voice (SUIT at 800–900), and both carry the same story: the 초성 lands huge, time drains as a band, and the reveal shows who collided with whom. The stage is never a dashboard of equal cards; it is one giant glyph pair, a full-width time band, and a single row of players counting up beneath it.

Density follows the phase. The round stage is nearly empty: glyph, clock, activity row, band. Operating screens (lobby roster, review, reveal list) become denser but stay one column of rows or two panels, never a grid of tiles competing for attention. On paper, everything sits in a centered 720px column with one unmistakable input, because the player's only job is to type.

Color is semantic before it is decorative. Cobalt is the world; white is the voice on stage; gold means a point was earned; coral means no (rejected) or hurry (last ten seconds, connection lost); mint means accepted; translucent white means "someone else wrote this too." Six avatar hues identify people and never borrow gold.

**Key Characteristics:**
- Two surfaces, one system: cobalt stage (`.stage`) for the projector, cool paper (`.paper`) for laptops.
- One typeface, SUIT variable, self-hosted; weight does the hierarchy work.
- Glyphs and numerals are the largest things on any screen, and every changing number is tabular.
- Time is always a horizontal draining band; urgency turns it coral.
- Collisions are drawn as shared chips carrying the avatars of everyone who wrote the word.
- Depth on stage comes from translucent white layers; depth on paper comes from soft cobalt-tinted shadows.

## Colors

A saturated cobalt world with a strict semantic code: white speaks, gold pays, coral refuses or hurries, mint accepts.

### Primary
- **Stage Cobalt** (cobalt-800): the stage floor behind every host screen, under a top-center floodlight of **Floodlight Blue** (stage-glow). Also the text color on white room keys and glyph badges.
- **Ink Cobalt** (cobalt-700): the paper surface's single accent: primary buttons, the player's glyph, the score hero, the player's own unique-word chips, the wordmark tile.
- **Bright Cobalt** (cobalt-600): hover state of paper primaries, the composer outline, input focus borders, the paper time band.
- **Night Cobalt** (cobalt-950): text on white and gold (stage primary buttons, unique-word chips, the winner's podium block); its rgba form tints every veil and shadow.
- **Cobalt Mist / Wash** (cobalt-100, cobalt-50): selected and hover fills on paper (choice cards, menu rows, the player's own rank row, quiet buttons); cobalt-300 is the paper focus ring and the "mine" row border.

### Secondary
- **Prize Gold** (gold): points earned and nothing else: unique-word chips, point numerals on reveal rows, the leader's rank, the first-place podium block and its points, the first reveal row's tint.

### Tertiary
- **Signal Coral** (coral): rejection and urgency. The 기각 state in review, the 이의 (dispute) tag, rejected-word chips (as a 14% wash with **Coral Blush** text, coral-soft), the clock and band in the last ten seconds, and the disconnect banner. Text on solid coral is **Ember Ink** (coral-ink).
- **Verdict Mint** (mint): accepted. The 인정 state in review, accepted tags (20% wash with **Mint Glow** text, mint-soft), the live dot on the player's waiting screen. Text on solid mint is **Pine Ink** (mint-ink).

### Neutral
- **Stage White** (stage-fg): all primary stage text, primary stage buttons, room keys, the band at rest.
- **Haze Periwinkle** (stage-fg-2) and **Dim Periwinkle** (stage-fg-3): secondary and tertiary text on cobalt (captions, counts, rank numbers, zero scores).
- **Glass Layers** (stage-surface, stage-surface-2, stage-edge): translucent white panels, rows, pills, and their 1px edges. **Collided Glass** (stage-collided) is the 0-point word chip. **Cobalt Well** (stage-well) sinks the issue rows inside review panels.
- **Cool Paper** (paper) and **Sheet White** (paper-raised): the player's page and the cards, inputs, and chips that sit on it.
- **Night Ink** (ink), **Slate Ink** (ink-2), **Mist Ink** (ink-3): primary, secondary, and tertiary text on paper; also menus and dialogs, which are paper even on the stage. **Placeholder Slate** (placeholder) is input placeholder text only.
- **Hairline** (line) and **Firm Hairline** (line-strong): borders on paper; firm for inputs, steppers, and quiet buttons.
- **Status on paper**: **Signal Red** (signal-red) for errors, rejected tags, danger menu items; **Urgent Red** (urgent-red) for the last-ten-seconds timer and band on paper and the destructive dialog button; **Amber** (amber-ink on amber-wash) for "not in dictionary" and duplicate notes; **Green** (green-ink on green-wash) for accepted tags and success feedback; **Red Wash** (red-wash) behind rejected chips and active 이의 buttons; **Collided Grey** (dup-wash) behind 0-point chips.

### Avatar Hues
Six initial discs, assigned in join order and reused cyclically: **Ember** (avatar-ember), **Jade** (avatar-jade), **Sky** (avatar-sky), **Lilac** (avatar-lilac), **Rose** (avatar-rose), **Lime** (avatar-lime). The initial is always **Avatar Ink** (avatar-ink). The same name gets the same hue on every screen.

### Named Rules
**The Gold Is Earned Rule.** Gold marks points that were scored: unique words, point totals, the leader. It never decorates, never marks activity, and never colors an avatar.

**The Coral Means No Rule.** Coral (and its paper counterparts, Signal Red and Urgent Red) appears only for a rejected or disputed (이의) word, a destructive action, the last ten seconds, or a lost connection. If nothing is wrong and nobody is out of time, there is no coral on screen.

**The One Accent Paper Rule.** The player's paper carries cobalt as its only accent. Status hues appear only inside tags, feedback lines, and chips, never as fills for layout or buttons.

## Typography

**Display Font:** SUIT (variable, weights 100–900, self-hosted woff2) with Pretendard, Apple SD Gothic Neo, Malgun Gothic, system-ui
**Body Font:** SUIT, same stack
**Label/Mono Font:** none; labels are SUIT, numerals are SUIT with tabular figures

**Character:** One geometric Korean sans, pushed to 900 for anything the room must read at distance and relaxed to 500–600 for instructions. Letter-spacing tightens as size grows (−0.01em body, −0.035em headlines), except the 초성 glyphs, which open up (0.01em stage, 0.06em paper) so the two consonants read as a pair.

### Hierarchy
- **Display, stage** (display-stage): the 초성 on the projector, centered, with a soft cobalt text shadow. Nothing else uses this size.
- **Display, paper** (display-paper): the same 초성 on the player's laptop, in Ink Cobalt.
- **Countdown numeral** (numeral-countdown): 3·2·1 before each round, stage and paper (paper scales to clamp(110px, 26vw, 180px)).
- **Clock numeral** (numeral-clock): remaining seconds, top-right of the round stage, with the 초 unit at 0.4em in 800.
- **Score numeral** (numeral-score): points on reveal rows; drops to 40px in the two-column reveal and 36px under 900px. Paper's score hero is clamp(80px, 18vw, 120px) at −0.04em.
- **Headline** (headline): the lobby's join instruction; paper headlines run clamp(26px–34px, 5–7vw, 36px–48px) at 800–900.
- **Title** (title): review and reveal headings, with the round's 초성 set in a white badge beside them.
- **Small title** (title-sm): panel and section headings, dialog titles (22px on sheets).
- **Name** (name): player names on reveal rows (20px in two-column mode).
- **Body** (body): instructions and descriptions at 500–600; keep running copy under 64ch.
- **Label** (label): field labels, captions, meta lines, pills; 600–700 at 13–14px.
- **Chip** (chip): word chips; paper's own-word chips run 17px.
- **Button** (button, button-xl): 15px default, 18px large, 24px at 800 for the lobby start and pause-veil actions.

### Named Rules
**The Heavy Voice Rule.** Hierarchy comes from weight and size in one family. Glyphs, numerals, and names sit at 800–900; nothing on either surface goes below 500.

**The Tabular Numbers Rule.** Every number that changes while someone watches (clock, counts, scores, ranks, steppers) uses tabular figures so the layout never jitters.

## Layout

The stage is a fixed-viewport projector canvas. A fixed topbar (wordmark left, status pill and 진행 관리 menu right) floats over every screen; screens start 96px down with stage gutters of clamp(20px, 3vw, 40px). The round stage is a three-row grid: the glyph fills the free space and centers, the controls and activity row sit above, and the time band runs edge to edge at the very bottom by cancelling the gutter. The clock pins top-right; a one-line hint pins top-left.

Operating screens cap their width (lobby 1600px, review and reveal 1480px, final 1200px) and split into two columns: the lobby gives the join block (QR, URL, room keys) 1.2fr and the roster 1fr; review gives the issue list 1.1fr and the word cloud 1fr. Reveal stacks full-width rows, switching to two columns when the room is large. The roster is an auto-fill grid of 150px-minimum tiles.

The paper is a single centered column, 720px max, with gutters of clamp(16px, 4vw, 32px). Join and landing forms narrow further (520px landing). Round order top to bottom: round label and timer, glyph, band, composer, the player's own words.

Rhythm is 6/8/12/18/28: 6–8px inside chip clusters and row lists, 12px between related controls, 18px between groups, 28px between major blocks. A single breakpoint at 900px collapses lobby and review to one column, tightens reveal rows, and stacks the stage footer.

### Named Rules
**The Full-Bleed Band Rule.** On the stage, time is a 16px band across the entire bottom edge, never a ring and never inset. On paper it is an 8px rounded band directly under the glyph.

## Elevation & Depth

A hybrid that splits by surface. The stage is lit, not stacked: a radial floodlight of Floodlight Blue falls from the top center onto Stage Cobalt, and panels, rows, pills, and tiles are translucent white layers with 1px white edges. Only physical objects cast shadows on stage (the white primary button, room keys, the QR plate, the glyph), and those shadows are deep cobalt, never black. Paper uses soft, two-layer cobalt-tinted shadows for cards and floating UI, and hairline borders for everything inline. Veils (pause, dialog backdrops) are cobalt at 55–72% with a 6–10px backdrop blur on stage, Cool Paper at 82% with 8px blur on laptops.

### Shadow Vocabulary
- **Paper rest** (`box-shadow: 0 1px 2px rgba(16, 26, 143, 0.06), 0 4px 12px rgba(16, 26, 143, 0.06)`): cards and the composer.
- **Float** (`box-shadow: 0 2px 4px rgba(16, 26, 143, 0.08), 0 16px 40px rgba(16, 26, 143, 0.12)`): menus, dialogs, drawers, toasts, the disconnect banner.
- **Stage lift** (`box-shadow: 0 6px 20px rgba(10, 16, 96, 0.35)`): white primary buttons on cobalt.
- **Stage object** (`box-shadow: 0 10px 28px rgba(10, 16, 96, 0.35)`; QR plate `0 20px 50px`): room keys and the QR card.
- **Glyph glow** (`text-shadow: 0 18px 60px rgba(10, 16, 96, 0.45)`): the stage 초성 only.
- **Paper primary** (`box-shadow: 0 6px 16px rgba(31, 48, 207, 0.28)`): cobalt buttons on paper.
- **Focus halo** (`box-shadow: 0 0 0 4px rgba(48, 68, 230, 0.16)`; composer `0 0 0 6px rgba(48, 68, 230, 0.12)`): input focus and the always-on composer.

### Named Rules
**The Cobalt Shadow Rule.** Every shadow and veil is tinted from the cobalt family. No neutral grey or black shadows on either surface.

**The Glass Stage Rule.** On cobalt, depth is translucent white (7%, 12%, 16% edge). Solid fills on the stage are reserved for white (voice and primary action), gold (points), coral and mint (verdicts), and the six avatar hues (people).

## Shapes

Friendly, firm rectangles for everything you press or read in, and full pills for everything that is a token of the game. Buttons, inputs, tiles, and list rows use 12px corners; panels, room keys, menus, and large buttons 14px; cards, sheets, the composer, and the extra-large button 18px; reveal rows and the landing host link sit between at 16px, and the QR plate at 20px. Pills (999px) are for word chips, tags, status pills, activity counters, the disconnect banner, and the paper time band. Avatars are perfect circles. Borders are 1px on stage (translucent white) and 1–1.5px on paper (Hairline or Firm Hairline); the composer's 2px Bright Cobalt outline is the only heavy border in the system. The podium blocks round only their top corners (16px) so they stand on the floor.

### Named Rules
**The Pill Is a Token Rule.** A pill means "a thing in the game": a word, a tag, a count, a status. Commands are never pills; a word chip may be pressable only to select its word.

## Components

### Buttons
Confident and chunky, sized for a projector remote-control hand and a laptop trackpad alike.
- **Shape:** gently squared (button-stage-primary and siblings use rounded.md); large 14px; extra-large rounded.xl; small 9px at 34px height.
- **Stage primary:** white with Night Cobalt text and the stage lift shadow; hover shifts to Cobalt Wash. One primary per screen (게임 시작, 결과 공개, 한 명씩 공개, next round).
- **Stage ghost:** Glass Layer fill with a 1px edge and white text; hover deepens the glass. Used for secondary controls (pause, close now, reopen review, the 진행 관리 menu).
- **Paper primary:** Ink Cobalt with white text and the paper primary shadow; hover Bright Cobalt.
- **Paper quiet:** Sheet White with a Firm Hairline border; inside dialogs, quiet is a Cobalt Wash fill and the confirm is Ink Cobalt (or Urgent Red when destructive).
- **Hover / Focus / Active:** 160ms ease-out transitions on background, border, and transform; press scales to 0.97. Focus is a 3px outline: white with 3px offset on stage, Cobalt Mist (cobalt-300) with 2px offset on paper.
- **Disabled:** 40% opacity, not-allowed cursor.
- **Icons:** Lucide line icons from the local sprite at 1.15em, stroke 2.2, leading the label.

### Chips
- **Collision chips (stage reveal):** unique words are solid Prize Gold with Night Cobalt text; collided words are Collided Glass with a 2px strike-through and the avatars of everyone who also wrote them, overlapped by 6px with a 2px Stage Cobalt ring; rejected words are a coral wash with Coral Blush text and a strike-through.
- **Paper result chips:** unique words Ink Cobalt on white text, collided Collided Grey with strike-through and Mist Ink, rejected Red Wash with Signal Red and strike-through.
- **Word cloud chips (review):** Glass fill, count badge in a periwinkle capsule; a pinned chip gets a white border, a rejected chip a coral wash with strike-through.
- **Own-word chips (paper, writing):** Sheet White with a 1.5px Hairline border, 17px 800 text, a round remove button that fills Cobalt Wash on hover; they scale in over 260ms.
- **Tags:** 24px pills at 12px 800: stage tags are tinted washes (white, coral, mint); paper tags pair a wash with its ink (green, red, amber, cobalt for "내 단어").

### Cards / Containers
- **Corner Style:** stage panels rounded.lg; paper cards rounded.xl.
- **Background:** stage panels and rows are Glass Layers; paper cards are Sheet White on Cool Paper.
- **Shadow Strategy:** stage containers cast no shadow; paper cards use Paper rest (see Elevation & Depth).
- **Border:** 1px stage-edge on stage; none on paper cards, 1px Hairline on paper list rows.
- **Internal Padding:** 20px stage panels; clamp(20px, 4vw, 32px) paper cards; 10–16px rows.

### Inputs / Fields
- **Style:** Sheet White, 1.5px Firm Hairline border, rounded.md, 48px tall, 16px 600 text. Labels sit above in 14px 700 Slate Ink; help text below in 13px Mist Ink.
- **Focus:** border becomes Bright Cobalt with a 4px Focus halo; no outline.
- **Error:** a Signal Red 14px 700 line under the form, reserving its height so the layout never jumps.
- **Room code input:** 28px 900, centered, uppercase, 0.3em tracking, 64px tall.
- **Stepper:** a bordered three-cell row with Cobalt Wash end buttons and an 18px 800 tabular center.
- **Choice cards:** radio rows with a 1.5px Hairline border; checked state is a Bright Cobalt border on Cobalt Wash.

### Navigation
- **Stage topbar:** fixed, transparent, wordmark left (a white 36px tile with the cobalt ㅊㅅ mark, then 초성 게임 at 20px 800), round pill beside it, status pill (player count and code, values in white 800) and the ghost 진행 관리 menu button right.
- **Menu:** a white paper card (rounded.lg, Float shadow) dropping from the top right with a 160ms scale-in; rows are 15px 700 Night Ink with Mist Ink icons, Cobalt Wash on hover, danger rows in Signal Red.
- **Paper header:** the same wordmark with a cobalt tile, the player's avatar and name right.

### Word Composer (signature)
The one unmistakable input. A Sheet White bar with a 2px Bright Cobalt border and a 6px cobalt halo that is on whenever writing is open, holding a 60px input at clamp(22px, 4vw, 28px) 700 and a 60px paper primary 추가 button. When writing is closed or paused, the bar drops to a Firm Hairline border with only the Paper rest shadow. Below it: a help line with a keycap-styled Enter, then a one-line feedback slot colored by outcome (green, amber, red).

### Time Band and Clock (signature)
The stage band is a 16px strip at 14% white with a white fill that scales from the left on a 250ms linear transition; in the last ten seconds the fill and the clock numeral turn coral. The paper band is the 8px rounded version in Bright Cobalt over Hairline, turning Urgent Red.

### Activity Row (signature)
During writing, each player is a pill (avatar, name, tabular count) in a single centered row above the band. When a count rises, the avatar bumps to 1.22× over 320ms and a small "+N" rises and fades over 900ms. Words are never shown.

### Reveal Rows (signature)
Full-width Glass rows (16px corners): rank, large avatar, name with running total, the row's collision chips, and the score numeral in gold (Dim Periwinkle when zero). Rows reveal one at a time from last place to first, each entering over 520ms (rise 18px, unblur); the first-place row takes a 12% gold wash and a 45% gold border.

### Avatar Disc
A circle filled with one of the six avatar hues and the name's first character in Avatar Ink at 800: 36px default, 30px small (with a Stage Cobalt ring when overlapping in chips), 56px on reveal rows, 96px (11vh on the podium) for hero use.

### Room Code Keys
Each room-code character on its own white key, clamp(52px, 8vh, 96px) wide at a 0.86 aspect, 900 weight in Stage Cobalt, with the Stage object shadow. On paper the code appears inline in Ink Cobalt 900 with 0.08–0.12em tracking.

## Do's and Don'ts

### Do:
- **Do** make the 초성 the largest element on any round screen: display-stage on the projector, display-paper on laptops.
- **Do** keep gold for earned points only: unique-word chips, point numerals, the leader's rank, the winner's podium.
- **Do** reserve coral for rejection and urgency: rejected words, 기각, the last ten seconds of clock and band, the disconnect banner.
- **Do** draw collisions as shared chips that carry the avatars of everyone who wrote the word, struck through.
- **Do** build depth on the stage from translucent white layers (stage-surface, stage-surface-2, stage-edge) and tint every shadow from the cobalt family.
- **Do** use tabular numerals for every live number, and SUIT at 800–900 for glyphs, numerals, and names.
- **Do** keep one stage primary button (white on cobalt) and one paper primary (Ink Cobalt) per screen.
- **Do** use Lucide line icons from the local sprite (1.15em, stroke 2.2) beside their labels; ship every font and icon inside the folder.
- **Do** honor reduced motion: animations and transitions collapse to 1ms and confetti does not run.

### Don't:
- **Don't** show time as a circular progress ring or an inset bar on the stage; time is the full-bleed band.
- **Don't** lay out the stage as a dashboard of equal cards; one glyph, one band, one row of players.
- **Don't** give an avatar the gold hue, or use gold for activity, decoration, or emphasis.
- **Don't** use coral or the paper reds when nothing is wrong and nobody is out of time.
- **Don't** add a second accent to the paper surface; status hues stay inside tags, chips, and feedback lines.
- **Don't** use neutral grey or black shadows, or solid grey surfaces on the stage.
- **Don't** introduce a second typeface or a system display font; SUIT carries every role.
- **Don't** use text characters (−, +, ×, →) as icons; use the sprite.
- **Don't** make commands into pills; pills are words, tags, counts, and statuses.
