# Example: a two-column journal article

A real conversion, unedited, so you can judge the output for yourself.

**Source:** Elena D. Kallestinova, "How to Write Your First Research Paper,"
*Yale Journal of Biology and Medicine* 84(3), 2011, pp. 181-190.
[PDF](https://poorvucenter.yale.edu/sites/default/files/2025-02/hows_to_write_your_first_research_paper_2011.pdf)
· [PubMed Central](https://pmc.ncbi.nlm.nih.gov/articles/PMC3178846/)

10 pages, two-column layout, section headings set in small caps, four boxed
"tables" that are really lists, and a footnote that interrupts the first
paragraph. A good stress test.

| File | Command | Time |
|---|---|---|
| [fast.md](fast.md) | `pdf2md paper.pdf` | 2.7 s |
| [deep.md](deep.md) | `pdf2md paper.pdf --deep` | 20 s |

```
ok      10 pp  ~  8,965 tok     2.7s  first_research_paper.md
      saves up to ~15,680 tok of page images vs sending the PDF to Claude
      normalized 11 small-caps headings
      restored 1 line-break hyphens
```

Timings are from a 24-thread laptop CPU. No GPU was used.

## Tokens saved

These are estimates, not billed figures. Markdown size uses the common
4-characters-per-token rule. PDF cost uses Anthropic's
[published PDF pricing](https://platform.claude.com/docs/en/build-with-claude/pdf-support):
when a PDF is sent to Claude, each page is supplied as its extracted text
*plus* a page image of up to 1,568 tokens.

| | Tokens (estimate) |
|---|---|
| Sending the PDF to Claude: text | ~9,000 |
| Sending the PDF to Claude: 10 page images | up to 15,680 |
| **PDF total** | **up to ~24,700** |
| **Reading the converted Markdown instead** | **~9,000** |
| **Saved per full read** | **up to ~15,700 (about 64%)** |

Two further savings are not in that table:

- The conversion itself costs the model nothing. It runs on the local CPU and
  returns only the four summary lines shown above.
- With Markdown on disk, an agent can search for the passage it needs and read
  only that. Asking about one section of this paper costs a few hundred
  tokens, not nine thousand.

## Fast or deep?

For this document, deep mode gives the better text and fast mode the better
structure.

| | fast.md | deep.md |
|---|---|---|
| Heading levels | Title is `#`, sections `###`, sub-items `####` | Every heading is `##` |
| Bold and italics | Kept | Dropped |
| Paragraphs across the column break | Split in two at the break, footnote in between | Joined correctly |
| Numbered lists in the boxed tables | Run together on one line | One item per line |

That matches the general advice: start with fast mode, and reach for `--deep`
when a multi-column layout scrambles the reading order.

## What still goes wrong

Left in on purpose. These are in both files.

- **Small caps in body text.** The journal sets some capitals in a small-caps
  font, so a few come out lowercase: "one of the stumbling blocks" at the
  start of a sentence, "How could i formulate". Headings are repaired
  (`3. COnTInue WITH DRaFTS` becomes `3. CONTINUE WITH DRAFTS`); body text is
  not, because there is no safe way to tell which letters were affected.
- **The correspondence footnote** lands in the middle of the introduction,
  where it sits on the page.
- **The boxed tables are not Markdown tables.** They are lists in the original
  and stay lists.

## License of this example

The article is © 2011 Yale Journal of Biology and Medicine, published open
access under the Creative Commons
[CC BY-NC](https://creativecommons.org/licenses/by-nc/3.0/) license, which
permits use, distribution and reproduction in any medium provided the original
work is properly cited, and not for commercial purposes.

`fast.md` and `deep.md` are machine conversions of that article and remain
under CC BY-NC. The MIT license on the rest of this repository does not apply
to them.
