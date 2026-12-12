import sys
from PIL import Image

def png_to_ico(input_path, output_path):
  img = Image.open(input_path)
  # Includes standard multi-resolution sizes for favicons and desktop apps
  icon_sizes = [
      (16, 16),
      (24, 24),
      (32, 32),
      (48, 48),
      (64, 64),
      (128, 128),
      (256, 256),
  ]
  img.save(output_path, format="ICO", sizes=icon_sizes)

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Error: Insufficient parameters!")
        print(f"Note: <input-file.png> should exist, <output-file.ico> will be overwritten if exists")
        print(f"Usage: {sys.argv[0]} <input-file.png> <output-file.ico>")
    else:
        png_to_ico(sys.argv[1], sys.argv[2])
