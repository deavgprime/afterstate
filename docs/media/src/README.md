# Visual documentation sources

These diagrams use the Flightrec visual format and adapted drawing kit. See [source attribution](THIRD_PARTY.md) and [Apache-2.0 license](LICENSE.flightrec).

Generate the four component diagrams and their static alternatives with the Python standard library:

```sh
python3 docs/media/src/diagrams.py
```

The diagrams illustrate architecture, disposal admission, read-only observation and owned recovery. They are explanatory illustrations, not recorded test evidence. Each SVG includes a title, description and reduced-motion treatment. Separate `-static.svg` files provide an explicit motion-free alternative.
