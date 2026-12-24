# Review: #528 The look step draws the sample page

**What is wrong.** The look server answers `/` with the design-system sample page, but `/` is the Overview. A look of the Overview drew the wrong page and passed.

**The fix.** The look server answers each Desk path with its own sample (the design page stays at `/design`), and a look fails when the browser did not end on the path it named. Phone width is already drawn by default; a test pins it.

**Proof.** A test that `/` serves the Overview, and one that a page landing elsewhere fails with no image.

**Decisions for you.** Whether pages should mark which page they are (recommended: not now); pages that need a query stay under `/sample/`.
