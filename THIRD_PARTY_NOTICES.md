# Third-party notices

The repository includes copies of the following third-party software, so the
instrument and its control PC work without internet. They keep their own
licences, which are listed here.

## Web UI ([`src/static/vendor/`](src/static/vendor))

| component | version | licence | copyright |
|---|---|---|---|
| [Chart.js](https://www.chartjs.org/) (`chart.umd.min.js`) | 4.4.1 | MIT | Copyright (c) 2014-2022 Chart.js Contributors |
| [chartjs-plugin-zoom](https://github.com/chartjs/chartjs-plugin-zoom) (`chartjs-plugin-zoom.min.js`) | 2.0.1 | MIT | (c) 2016-2023 chartjs-plugin-zoom Contributors |
| [Hammer.JS](https://hammerjs.github.io/) (`hammer.min.js`) | 2.0.7 | MIT | Copyright (c) 2016 Jorik Tangelder |
| [DM Sans](https://github.com/googlefonts/dm-fonts) (`fonts/dmsans-*.woff2`) | Google Fonts | SIL Open Font License 1.1 | Copyright 2014 The DM Sans Project Authors |
| [DM Mono](https://github.com/googlefonts/dm-mono) (`fonts/dmmono-*.woff2`) | Google Fonts | SIL Open Font License 1.1 | Copyright 2020 The DM Mono Project Authors |

The full text of the font licence is in
[`src/static/vendor/fonts/OFL.txt`](src/static/vendor/fonts/OFL.txt). The MIT
licence of the three JavaScript libraries:

```text
MIT License

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Python wheels ([`vendor/wheels/`](vendor/wheels))

The wheels are unmodified copies of the packages on PyPI. Each one carries its
own licence in its `*.dist-info` folder.
