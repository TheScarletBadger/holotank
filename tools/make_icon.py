"""Draws the robot's face as the app icon. Run from the project folder; needs Pillow."""
from PIL import Image, ImageDraw

S = 1024
img = Image.new("RGBA", (S, S))
d = ImageDraw.Draw(img)
d.rounded_rectangle((16, 16, 1008, 1008), 210, "#050a14")
for i in range(1, 5):
    p = 16 + i * 198
    d.line((p, 40, p, 984), "#0f5fc4", 8)
    d.line((40, p, 984, p), "#0f5fc4", 8)
d.line((512, 300, 512, 180), "#4a5a6e", 32)
d.ellipse((452, 90, 572, 210), "#ff5f4a")
for x in (90, 844):
    d.rounded_rectangle((x, 440, x + 90, 690), 40, "#ff5f4a")
d.rounded_rectangle((140, 280, 884, 850), 170, "#f5b81c")
d.rounded_rectangle((220, 365, 804, 765), 110, "#4a5a6e")
d.rounded_rectangle((250, 395, 774, 735), 88, "#050a12")
for x in (365, 579):
    d.rounded_rectangle((x, 460, x + 80, 590), 40, "#6dffa0")
d.arc((402, 520, 622, 680), 30, 150, "#6dffa0", 24)
img.resize((256, 256), Image.LANCZOS).save("holotank.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
img.resize((128, 128), Image.LANCZOS).save("web/icon.png")
