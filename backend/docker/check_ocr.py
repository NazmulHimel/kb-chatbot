"""Can this installation read a scanned page? Run while the image is built, without network.

docling chooses the OCR engine from what is installed and only fails at the first scanned PDF.
With onnxruntime it takes models that come inside the rapidocr package. Without it, it downloads
others into that package's folder, which belongs to root here, and PyTorch refuses their format.
"""

import sys

import numpy as np
from docling.datamodel.accelerator_options import AcceleratorOptions
from docling.datamodel.pipeline_options import OcrAutoOptions
from docling.models.stages.ocr.auto_ocr_model import OcrAutoModel
from PIL import Image, ImageDraw, ImageFont

engine = OcrAutoModel(
    enabled=True,
    artifacts_path=None,
    options=OcrAutoOptions(),
    accelerator_options=AcceleratorOptions(device="cpu"),
)._engine
if engine is None:
    sys.exit("docling found no usable OCR engine")

picture = Image.new("RGB", (600, 120), "white")
ImageDraw.Draw(picture).text((30, 30), "Warranty 37", fill="black", font=ImageFont.load_default(48))
found = engine.reader(np.array(picture)).txts or ()
print("read:", found)
if "37" not in " ".join(found):
    sys.exit("the OCR engine could not read the test picture")
