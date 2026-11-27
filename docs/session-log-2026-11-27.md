# Session Log — 2026-11-27

Record of the League of Robots' second working session with the mission
owner, continuing from `docs/session-log-2026-11-26.md`. This session was
about the League's second built project: ImaDeco, a command-line image
decoder, inspector and recovery tool.

## Mission 2: ImaDeco, first release (v0.1)

**Goal:** build an image decoder that reads JPEG, PNG, BMP and GIF from
scratch, on the Python standard library only, and converts to PNG.

**Design (Borax, via the harness architect stage, ADRs 1-6):**
- Strategy pattern: one decoder module per format behind a magic-byte
  registry (ADR-1); stdlib only, lookup tables over clever code (ADR-2);
  dual human/JSON output (ADR-3); a minimal PNG encoder for output (ADR-4);
  a custom error hierarchy: unsupported / corrupt / out-of-scope (ADR-5);
  a uniform decoded representation (L/RGB/RGBA, top-down) (ADR-6).

**Build and verification (Clamps, Tinny Tim, Robot Santa, URL, Eddie):**
- Hand-written pure-Python JPEG decoder (Huffman, IDCT, YCbCr, restart
  markers, subsampling), first validated byte-by-byte against a real
  photograph, then pinned with quadrant-mean tests.
- Test fixtures are deliberately independent writers (uncompressed BMP,
  literal-code GIF LZW, filter-0 PNG) so decoder bugs cannot hide behind a
  matching encoder bug.
- URL's security audit shaped the PNG decompression cap (decompression
  bombs fail fast); no secrets in code.
- 36 tests passing; the full pipeline ran through the harness with the
  Mistral adapter, and the owner approved v0.1 at the final gate.
- At the owner's request the project was renamed from its working title to
  ImaDeco and all team references were removed from the code and README
  (private-repo convention).

## Mission 3: ImaDeco v0.2, a separate identity from ImaPort

**Goal:** differentiate ImaDeco from the owner's browser-based converter
ImaPort by making ImaDeco a standalone inspection-and-recovery tool.

**Design (Borax, ADRs 7-10):** inspection/forensics instead of more
conversion formats (ADR-7); `inspect`/`verify` built as structure walks that
do not require a pixel decode (ADR-8); `salvage` as lenient decode
strategies in the same parsers, not a second code path (ADR-9); new exit
code 3 meaning "recovered with partial loss" (ADR-10).

**Shipped:** `inspect`, `verify`, `salvage` subcommands plus batch/directory
mode. JPEG salvage and interlaced-GIF salvage were honestly deferred with
clear messages rather than faked. 60/60 tests passing. A real CRC bug (CRC
computed over the chunk body instead of type + body) was caught by smoke
testing against an independent known-good fixture.

## Mission 3.1: repo separation

- The owner decided ImaDeco should live in its own repository. The GitHub
  connector cannot create repositories (403 from the integration), so the
  owner created the private repo `imadeco` manually; the project (package,
  60 tests, README, MIT LICENSE the owner chose) was pushed there and the
  `imadeco/` copy was removed from this harness repo.
- Lesson: GitHub file deletion is per-file, so directory removals are one
  commit per file; decide repo layout before publishing.

## Mission 3.2: new standing order

- Owner request, now embedded in every role's prompt: the League does not
  cut corners; do everything the proper way whenever possible; when the
  proper way is genuinely impossible, say so explicitly and get the owner's
  approval for any workaround; never silently substitute a shortcut.

## Mission 3.3: documentation review

- Robot 1-X reviewed the docs produced through the harness against the
  actual code and test runs. Fixed and pushed: an unsupported WebP example
  in the ImaDeco README, version drift in troubleshooting prose, an
  out-of-date one-sentence summary, an inspect/decode naming collision,
  and the harness sign-off EOF fix (`cli.py` + `tests/test_cli_eof.py`)
  which had been pending sign-off.
- Parked as ideas at the owner's request: a maintenance note for the
  ImaDeco README and splitting salvage caveats out of the formats table.
  This session log itself was one of those parked items, now done.

## Release status

- The harness is at v0.1.1 plus the EOF regression fix; 21/21 tests.
- ImaDeco v0.2 lives in the private repo `lembeschwifty/imadeco` (MIT),
  published with the owner's sign-off; sources are also preserved in the
  ImaDeco code and README canvases.
- Nothing further was deployed anywhere; any deployment still requires
  explicit sign-off.
