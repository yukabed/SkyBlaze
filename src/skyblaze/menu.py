# SkyBlaze - main menu (neon sci-fi style)

import random

from difficulties import DIFFICULTIES

BG = "#0a0e24"          # panel / button background
GLOW_TITLE = "#2fa8ff"  # title glow color


class MenuMixin:
    # ------------------------------------------------------------ helpers
    @staticmethod
    def _rect(t, cx, cy, w, h, fill, outline):
        t.penup()
        t.goto(cx - w / 2.0, cy - h / 2.0)
        t.setheading(0)
        t.color(outline, fill)
        t.pensize(3)
        t.pendown()
        t.begin_fill()
        for _ in range(2):
            t.fd(w)
            t.lt(90)
            t.fd(h)
            t.lt(90)
        t.end_fill()
        t.penup()

    def _rgb(self, c):
        try:
            r, g, b = self.canvas.winfo_rgb(c)
            return r // 257, g // 257, b // 257
        except Exception:
            return 255, 255, 255

    def _mix(self, c, bg, k):
        """Blend color c over bg; k=1 -> c, k=0 -> bg."""
        r1, g1, b1 = self._rgb(c)
        r2, g2, b2 = self._rgb(bg)
        return "#%02x%02x%02x" % (int(r2 + (r1 - r2) * k),
                                  int(g2 + (g1 - g2) * k),
                                  int(b2 + (b1 - b2) * k))

    @staticmethod
    def _poly(t, pts, fill, outline, width):
        t.penup()
        t.goto(pts[0])
        t.setheading(0)
        t.color(outline, fill if fill else outline)
        t.pensize(width)
        t.pendown()
        if fill:
            t.begin_fill()
        for p in pts[1:] + [pts[0]]:
            t.goto(p)
        if fill:
            t.end_fill()
        t.penup()

    def _panel(self, t, cx, cy, w, h, cut, fill, color, glow=True):
        """Button with cut corners and a soft neon glow."""
        x0, x1 = cx - w / 2.0, cx + w / 2.0
        y0, y1 = cy - h / 2.0, cy + h / 2.0
        pts = [(x0 + cut, y0), (x1 - cut, y0), (x1, y0 + cut), (x1, y1 - cut),
               (x1 - cut, y1), (x0 + cut, y1), (x0, y1 - cut), (x0, y0 + cut)]
        if glow:
            for width, k in ((11, 0.14), (7, 0.30)):
                self._poly(t, pts, None, self._mix(color, BG, k), width)
        self._poly(t, pts, fill, color, 3)

    def _draw_stars(self, t):
        if not hasattr(self, "_menu_stars"):
            rnd = random.Random(7)
            hw = getattr(self, "HW", self.HH)
            self._menu_stars = [
                (rnd.uniform(-hw, hw), rnd.uniform(-self.HH, self.HH),
                 rnd.choice((2, 2, 3, 4)),
                 rnd.choice(("#3a4a8a", "#5b6fc0", "#8fb4ff", "#c9a6ff")))
                for _ in range(70)
            ]
        for x, y, s, c in self._menu_stars:
            t.goto(x, y)
            t.dot(s, c)

    def _title_line(self, t, y, text, color):
        """Subtitle flanked by two thin lines."""
        t.color(color)
        t.goto(0, y)
        t.write(text, False, align="center", font=("Arial", 18, "bold"))
        for sign in (-1, 1):
            t.penup()
            t.goto(sign * 150, y + 12)
            t.pensize(2)
            t.pendown()
            t.goto(sign * 290, y + 12)
            t.penup()

    # --------------------------------------------------------------- menu
    def draw_menu(self):
        ui = self.ui
        ui.clear()
        ui.penup()
        self._draw_stars(ui)

        # title: glow offsets first, white text on top
        glow = self._mix(GLOW_TITLE, "#05081a", 0.55)
        font = ("Arial", 54, "bold")
        for dx, dy in ((-3, 0), (3, 0), (0, -3), (0, 3)):
            ui.color(glow)
            ui.goto(dx, 170 + dy)
            ui.write("SKYBLAZE", False, align="center", font=font)
        ui.color("#f2f7ff")
        ui.goto(0, 170)
        ui.write("SKYBLAZE", False, align="center", font=font)

        self._title_line(ui, 85, "Choose your difficulty", "#7fe3ff")

        bw, bh, gap = 380, 64, 22
        self.buttons = []
        for i, d in enumerate(DIFFICULTIES):
            cy = 20 - i * (bh + gap)
            self.buttons.append((0, cy, bw, bh))
            if i == self.selected:
                self._panel(ui, 0, cy, bw, bh, 12,
                            self._mix(d["color"], BG, 0.28), d["color"])
                ui.color("#ffffff")
                # side arrows
                for sign in (-1, 1):
                    ax = sign * (bw / 2.0 + 26)
                    self._poly(ui, [(ax + sign * 14, cy),
                                    (ax, cy + 14), (ax, cy - 14)],
                               d["color"], d["color"], 1)
                ui.color(d["color"])
            else:
                self._panel(ui, 0, cy, bw, bh, 12, BG, "#3f6fb0", glow=False)
                ui.color("#cfe6ff")
            ui.goto(0, cy - 15)
            ui.write("%d   %s" % (i + 1, d["name"]), False, align="center",
                     font=("Arial", 22, "bold"))

        sel = DIFFICULTIES[self.selected]
        ui.color(sel["color"])
        for j, line in enumerate(sel["desc"]):
            ui.goto(0, -225 - j * 26)
            ui.write(line, False, align="center", font=("Arial", 14, "bold"))
        ui.color("#7f89b5")
        ui.goto(0, -self.HH + 45)
        ui.write("Up/Down + Enter or 1/2/3 or click   |   in game: Left/Right or A/D, "
                 "Space = fire, P = pause, Esc = menu   |   Esc here = quit",
                 False, align="center", font=("Arial", 12, "normal"))

    def show_menu(self):
        self.loop_token += 1                   # stop any running game loop
        self.state = "menu"
        self.held.clear()
        self.player.hideturtle()
        self.bullet.hideturtle()
        for inv in self.pool:
            inv.t.hideturtle()
        self.active = []
        self.hud.clear()
        self.msg.clear()
        self._set_end_image(False)
        self.draw_menu()
        self.wn.update()

    def _set_end_image(self, show):
        if self.end_ready:
            try:
                self.canvas.itemconfigure("end", state="normal" if show else "hidden")
            except Exception:
                pass
