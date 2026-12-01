# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Plain static HTML/CSS/JS served by a small Node (Express + Socket.IO) server. No build step: the host may run it from an unzipped folder on a Windows laptop on a corporate network where `npm install` can fail, so every asset (fonts included) ships inside the folder and the pages must work with no internet access.

## Users

- **Host (facilitator)** at a company workshop. Runs the game from one laptop wired to a meeting-room projector, reads the screen from beside it, and drives every step: start, close, judge disputed words, reveal, reset.
- **Players**: workshop participants, roughly 5–30 colleagues, each on their own laptop browser in the same room. They join by QR code or room code, type as many words as they can before the timer ends, then watch the projector for the reveal.

## Product Purpose

A real-time 초성 (Korean initial-consonant) word game for an icebreaker slot. A 초성 such as `ㅅㄱ` appears; everyone writes words that fit; a word only you wrote scores 1, a word anyone else also wrote scores 0 (Boggle-style cancellation). Success: the room laughs at the reveal, nobody argues about scoring for long, and the host never has to explain where to type.

## Positioning

The collision is the game. Scoring rewards guessing what your colleagues will *not* think of, so the reveal (who collided with whom) is the social payoff, not the word list itself.

## Operating Context

- Round flow (confirmed by the host after a test run): **초성 공개 → 단어 작성 (timer) → 검토 → 결과 공개**. No betting or other extra phase.
- The projector is shared and public: during writing it shows live activity (who just added a word, per-person counts) but never the words themselves; words appear only after the deadline, in review.
- Validity comes from the 표준국어대사전 headword list; words not in it are rejected by default and the host may accept them, merge spellings, or reject. Players can flag (이의) a word during review.
- The host needs to be able to pause, cancel a round, end the game early, and reset scores mid-session.
- Projector conditions: a large screen read from across a meeting room, often washed out by room light.

## Capabilities and Constraints

- Configurable max players, round seconds, number of rounds, difficulty (by count of basic nouns per 초성), or a custom 초성 list.
- Reconnect on refresh or laptop sleep keeps a player's words.
- Korean IME composition must never drop or duplicate the last syllable on Enter.
- Raw submissions are logged per round for tuning the normalization rules.

## Brand Commitments

None. The game carries its own identity; no company logo or colors. Keep color and type in tokens so a brand could be applied later.

## Evidence on Hand

Real dictionary data (`data/words.txt`, `data/common.txt`, CC BY-SA 2.0 KR). No real player names, testimonials, or photos; demo names in screenshots are synthetic.

## Product Principles

1. Where to type and what to do next is obvious at a glance on every screen.
2. The projector is a stage: the 초성, the timer, and the reveal are legible from the back of the room.
3. Scoring is transparent: anyone can see why a word scored 0 or 1.
4. The host is never stuck: every phase has a way forward and a way out.

## Accessibility & Inclusion

Korean-first copy. High contrast for projectors. Respect reduced-motion. Full keyboard operation on the player screen (type, Enter, remove).
