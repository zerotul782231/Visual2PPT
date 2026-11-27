# Third-party components

The skill contains a small native PPTX writer from
[image-to-editable-ppt-skill](https://github.com/ningzimu/image-to-editable-ppt-skill/commit/b7be494e31a0ed56ef98716891db5474606b8cdf)
by ningzimu. Its original MIT license and source inventory ship with the vendored
files in `vendor/image-to-editable-ppt/`.

The base Python environment installs python-pptx, XlsxWriter, Pillow and lxml from
their published packages. Optional features install pdfplumber and pypdfium2
for papers, yt-dlp for public Bilibili sources, or latex2mathml for equations.
These distributions and their dependencies retain their own licensing and notices.

FFmpeg, WPS Presentation, Microsoft Office's `MML2OMML.XSL` and any image
generation adapter are supplied by the user. They are configured independently
of the skill ZIP.
