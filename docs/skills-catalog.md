# Skills catalog

The original private system this template came from used about a hundred agent skills. This page
lists them so you can install the same ones yourself. How skills work and how to install one is in
[`../skills/README.md`](https://github.com/Markus864/nymrax/tree/main/skills).

Two rules for this page:

- A link appears only where it was confirmed from a file that shipped with the skill (a lock file,
  a `SOURCE` note, or the skill's own header). Where there is no confirmed source, you will see
  "source: search the skill name". Search the name in your agent's skill finder (`npx skills find
  <name>`), on GitHub, or in a skills directory such as skills.sh.
- Read a third-party skill before you install it. A skill is instructions, and some carry scripts.
  Check what it runs, what network it calls and what files it touches. Check its license too.

## Included in Nymrax

These ten are written for Nymrax and live in the [`skills/`](../skills) folder. Install them as
described in the skills README.

| Skill | What it does |
| --- | --- |
| `graph-engineering` | When an agent job should be a graph (steps, routes, saved state, human approval) instead of one model looping, and how to build it. |
| `np-hard-good-enough` | Spot combination blow-ups; use a fast checker plus a good-enough search with a stop rule. |
| `ml-from-scratch` | Core machine learning from scratch, and which method to pick for a job. |
| `rust-when-and-how` | When to move a hot function from Python to Rust, and how (PyO3, standalone binary, Tauri). |
| `harness-refine` | Improve a skill or prompt from its own runs, with a checker and held-out tasks. Includes `refine.py` and an example. |
| `vault-write` | Write notes into an Obsidian vault safely: no BOM, LF endings, owner sections kept. |
| `prod-verify` | Verify a change through its real entry point, read-only first, before saying it works. |
| `safe-commit` | Careful commits: read the diff, stage named files only, no secrets, push only on the owner's word. |
| `nymrax-restart` | Restart the Nymrax server safely on any OS and check `/health`. |
| `nymrax-add-job` | Add a scheduled department job and verify it with `nymrax work tick`. |

## Third-party skills we used (install from their source)

### Higgsfield skills (AI image and video generation)

Source: https://github.com/higgsfield-ai/skills.
They drive the Higgsfield service, so you need a Higgsfield account. Install with
`npx skills add higgsfield-ai/skills` or copy the folders from the repository.

| Skill | What it does |
| --- | --- |
| `higgsfield-brandkit` | Set up and use a brand kit (colors, logo, style) for generated media. |
| `higgsfield-generate` | General image and video generation through Higgsfield. |
| `higgsfield-marketplace-cards` | Product and marketplace listing cards. |
| `higgsfield-product-photoshoot` | Product photo shoots from a product image. |
| `higgsfield-soul-id` | Train and use a consistent character or face identity ("Soul ID"). |
| `higgsfield-video-explainer` | Explainer videos. |
| `higgsfield-websites` | Generate website pages and assets. |
| `higgsfield-youtube-thumbnail` | YouTube thumbnails. |

These were not copied into Nymrax: they belong to their authors.

### AI-video acting and choreography prompt skills

Three prompt-writing skills for AI video and image models (Seedance and similar). They came from
third-party reference material and we know of no public source to link, so these are described
only. If you want the same effect, write your own skill from the descriptions or search the
skill names.

| Skill | What it does |
| --- | --- |
| `hellgrind-acting` | Writes living on-screen performance for AI video: describe behavior, not feelings; muscle-level physics, inner monologue, blink timing, small natural movements. |
| `hellgrind-cinedance` | A prompt architecture for Seedance video models: a 15-block skeleton, spatial blocking of subjects, lens and field-of-view wording, physics, lighting locks and positive constraints. |
| `hellgrind-lira` | Writes image prompts per model (character sheets, location sheets, props) with each image model's weak points in mind. |

### Anthropic official skills

Source: https://github.com/anthropics/skills (the repository name appeared in the plugin directory
on the original machine; check it there). Most Claude apps also bundle these.

| Skill | What it does |
| --- | --- |
| `docx` | Create and edit Word documents. |
| `pdf` | Read, fill, merge and create PDFs. |
| `pptx` | Create and edit PowerPoint decks. |
| `xlsx` | Create and edit spreadsheets, with formulas. |
| `skill-creator` | Help you write, test and improve your own skills. |
| `mcp-builder` | Build MCP servers that let an agent use an outside service. |
| `canvas-design` | Make posters and static visual art as PNG or PDF. |
| `frontend-design` | Distinctive, non-template visual design when building UI. |
| `webapp-testing` | Test a local web app with Playwright: click through it, take screenshots, read logs. |
| `doc-coauthoring` | A structured workflow for writing a document together with the agent. |

Others in the same family that the system had: `brand-guidelines`, `internal-comms`,
`theme-factory`, `web-artifacts-builder`, `algorithmic-art`, `slack-gif-creator`.

### GSAP animation skills

The official GSAP (GreenSock) skill set for the GSAP animation library. License: MIT.
Maker's site, seen in the skill text: https://gsap.com. Source: search "GSAP skills".

| Skill | What it does |
| --- | --- |
| `gsap-core` | The core API: `gsap.to/from/fromTo`, easing, stagger, defaults, `matchMedia` for responsive and reduced motion. |
| `gsap-timeline` | Timelines: sequencing, position parameter, nesting, playback. |
| `gsap-scrolltrigger` | Scroll-linked animation: pinning, scrub, triggers, parallax. |
| `gsap-plugins` | Plugins: Flip, Draggable, SplitText, ScrollSmoother, Observer, CustomEase and more. |
| `gsap-react` | GSAP in React and Next.js: `useGSAP`, refs, cleanup. |
| `gsap-frameworks` | GSAP in Vue, Svelte and other frameworks: lifecycle, scoping, cleanup. |
| `gsap-utils` | `gsap.utils` helpers: clamp, mapRange, snap, wrap, pipe and others. |
| `gsap-performance` | Keeping animations smooth: transforms, avoiding layout thrash, batching. |

### HyperFrames (HeyGen): video from HTML

Source: https://github.com/heygen-com/hyperframes.
HyperFrames renders a video from an HTML page. Install with `npx skills add heygen-com/hyperframes`.

| Skill | What it does |
| --- | --- |
| `hyperframes` | Read first: make, edit, animate and render any video (explainers, title cards, captions, charts, vertical clips). |
| `hyperframes-cli` | The HyperFrames command line, by job: scaffold, check, preview, render locally or in the cloud, publish. |
| `hyperframes-registry` | About 450 ready-made blocks and components (transitions, overlays, titles, captions, charts, camera moves). |
| `media-use` | Get or make media for a video: music, sound effects, images, icons, voiceover, transcripts, cutouts, color grades. |
| `reverse-any-video` | Rebuild an existing video as an editable HyperFrames project, checked frame by frame. |
| `style-sampling` | Make a new episode in a proven video style (collage explainer, finance explainer, science explainer and others). |

There is also a HyperFrames connector (MCP server) that edits your own clips; it is separate from these skills.

### Vercel skills

Source: https://github.com/vercel-labs/agent-skills (named inside the React skills; the finder
below comes from https://github.com/vercel-labs/skills, recorded in the original lock file).

| Skill | What it does |
| --- | --- |
| `react-best-practices` | React and Next.js performance rules from Vercel engineering (header name: `vercel-react-best-practices`). |
| `composition-patterns` | React composition patterns that scale: compound components, context, avoiding boolean-prop sprawl (`vercel-composition-patterns`). |
| `react-view-transitions` | Smooth page and element transitions with React's View Transition API (`vercel-react-view-transitions`). |
| `find-skills` | Search and install skills with the `npx skills` command (from `vercel-labs/skills`). |

### Marketing skills pack

Source: https://github.com/coreyhaines31/marketingskills (MIT; instructions only, no scripts; named
in each skill's `SOURCE` note). Install with `npx skills add coreyhaines31/marketingskills`.
`copywriting` also credits Profound's skills library, https://github.com/retieedra-profound/skills-marketing-library.

| Skill | What it does |
| --- | --- |
| `copywriting` | Write or rewrite marketing copy for pages, headlines, calls to action. |
| `copy-editing` | Edit and tighten existing copy; remove AI-sounding patterns. |
| `content-strategy` | Decide what content to make: topics, clusters, calendar. |
| `social` | Posts and scheduling for LinkedIn, X, Instagram, TikTok and Facebook; social listening. |
| `ad-creative` | Write and iterate ad creative for paid campaigns. |
| `marketing-psychology` | Mental models and persuasion principles for marketing decisions. |
| `launch` | Plan a product or feature launch. |
| `video` | Plan and write marketing video. |

### Instagram skills (`ig-*`)

A set of Instagram content skills. Several ship small scripts (hook scoring, caption linting, text
cleanup). Source: search the skill name.

| Skill | What it does |
| --- | --- |
| `ig-plan` | Plan the week: what to post, which format, when, who to engage with. |
| `ig-reel` | Write a Reel from a raw idea: hook options, script, on-screen text, timed beats. |
| `ig-caption` | Write and lint the caption, the first line, the ask and the hashtags. |
| `ig-carousel` | Build a carousel: cover, slide-by-slide copy, upload-sized files. |
| `ig-story` | Write the day's Stories: frame sequence, stickers, move people to messages. |
| `ig-comment` | Write comments on other people's posts that read as a person with an opinion. |
| `ig-reply` | Draft replies to comments on your own posts, sorted by which are worth answering. |
| `ig-dm` | Write direct messages that get replies: first message, collab pitch, follow-ups. |
| `ig-profile` | Score a profile out of 100 on a 12-part rubric and rewrite what loses points. |
| `ig-audit` | Post-mortem of past posts: what worked, why, and what to stop making. |
| `ig-viral` | Find reels working now in a niche, rank them, name the hook formula, build a swipe file. |
| `ig-repurpose` | Turn one long video, podcast or post into a week of reels and carousels. |
| `ig-human` | Strip machine fingerprints from a draft (dashes, slop words) and score it with a detection panel. |

### YouTube skills (`yt-*`)

A set of YouTube creator skills. Several ship small scripts (title lint, chapters, retention,
dead-air detection). Source: search the skill name.

| Skill | What it does |
| --- | --- |
| `yt-plan` | Plan a week or month of uploads sized to your real capacity. |
| `yt-script` | Write a script from an idea: hook options off 21 formulas, full script with retention beats. |
| `yt-package` | Write and lint the title and thumbnail text as one pairing. |
| `yt-seo` | Description, tags and search-facing text aimed at what people type. |
| `yt-chapters` | Chapters from a transcript, checked against YouTube's rules. |
| `yt-edit` | An edit decision list from a transcript: dead air, filler, retakes. |
| `yt-retention` | Read a retention export, find where viewers leave, say what to change. |
| `yt-shorts` | Find the Shorts hiding inside a long video. |
| `yt-comment` | Draft replies to comments in your voice, sorted by worth. |
| `yt-audit` | Audit a channel: packaging, consistency, the first fifteen seconds. |
| `yt-viral` | Find what is working in your niche and name the formula. |

### Video watching

| Skill | What it does |
| --- | --- |
| `watch` | Watch a video (link or file) like an editor: scene-change frames, pacing numbers, a close look at the first ten seconds, a transcript. Source: https://github.com/taoufik123-collab/claude-watch (MIT). Needs ffmpeg. |

### Design and front-end skills

| Skill | What it does | Source |
| --- | --- | --- |
| `taste-skill` | Art direction for websites that avoids generic "AI-made" looks; includes a browser inspector and a look-and-fix loop. | https://github.com/Leonxlnx/taste-skill (MIT) |
| `redesign-skill` | Upgrade an existing site or app to premium quality without breaking it. | https://github.com/Leonxlnx/taste-skill (MIT) |
| `ui-ux-pro-max` | UI and UX design intelligence: styles, palettes, font pairings, UX guidelines, chart types, stack-specific advice. | https://github.com/nextlevelbuilder/ui-ux-pro-max-skill (MIT) |
| `frontend-slides` | Animation-rich HTML presentations from scratch or from a PowerPoint file. | search the skill name |
| `extract-design` | Extract a website's whole design language into tokens, a Tailwind config, a theme and a preview. | search the skill name |
| `diagram-design` | Branded diagrams: architecture, flowcharts, sequences, timelines, org charts, swimlanes and more. MIT. | search the skill name |
| `anatomy` | Interactive isometric SVG figures that explain a technical idea as a physical object. MIT. | https://github.com/wheresryan22/anatomy |
| `playwright-cli` | Automate a browser and work with Playwright tests from the command line. | search the skill name |
| `machine-explorer` | Click-to-isolate 3D machine explorer in one offline HTML file, built from a machine's own drawings and documents. Written for specific machines; not included because it only fits them. | none |

### Animation and motion skills

| Skill | What it does | Source |
| --- | --- | --- |
| `emil-design-eng` | UI polish and animation decisions, encoding Emil Kowalski's design-engineering philosophy. | search the skill name |
| `design-motion-principles` | Motion expert (Emil Kowalski, Jakub Krehel, Jhey Tompkins techniques): build components with purposeful motion, or audit existing motion for AI-style tells. | search the skill name |
| `animate` | Build an animation from scratch, deciding in the right order: whether to animate, why, with what, how it interrupts and exits. | search the skill name |
| `choreograph` | Coordinate several elements animating together so the group reads as one motion. | search the skill name |
| `animation-vocabulary` | Turn a vague description of a motion effect into its exact name. | search the skill name |
| `animation-performance` | Keep web animation inside the frame budget and find the cause of dropped frames. | search the skill name |
| `find-animation-opportunities` | Read-only search for places that should animate (and reject the ones that should not). | search the skill name |
| `improve-animations` | Audit a codebase's motion code and write implementation plans for other agents. | search the skill name |
| `remove-animations` | Find and remove animation that has no purpose. | search the skill name |
| `break-ui` | Try to break a UI with worst-case data: long names, empty states, huge numbers, non-Latin text. | search the skill name |
| `transitions-dev` | Production-ready CSS transitions for badges, dropdowns, modals, card resizes and more. Site: https://transitions.dev; install with `npx skills add Jakubantalik/transitions.dev`. Free for personal and commercial use; the library itself may not be redistributed. | https://transitions.dev |
| `transitions-polish` | Polish existing motion against the transitions.dev scale (duration, distance, scale, blur, easing). Same license as above. | https://transitions.dev |
| `transitions-ui-generation` | Make a UI appear as if an AI agent is drawing it, from a dotted wireframe to the real thing. Same license as above. | https://transitions.dev |

### Vendor plugin skills (install through the vendor's plugin or connector)

These arrive as plugins or connectors with their own skills, not as loose skill folders. Install
them from the vendor's plugin directory or connector page, and search the vendor name.

| Plugin | What its skills do |
| --- | --- |
| Figma | Design to code, code to design, Code Connect, design systems, FigJam diagrams, motion and slides. |
| Cloudinary | Image and video asset management, transformations and docs lookup. |

## Selling pack

Every skill in the "Included in Nymrax" section is the owner's own original work. They are the
only skills this repository ships; everything else here is someone else's, so install it from its
source.
