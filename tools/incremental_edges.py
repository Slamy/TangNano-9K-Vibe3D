#!/usr/bin/env python3
"""Reference model for exact, division-free scanline edge stepping.

This is a feasibility prototype, not yet connected to the FPGA renderer.
All coordinates are integer Q4 screen samples, matching geometry.sv.
"""

from dataclasses import dataclass


@dataclass
class EdgeWalker:
    """Keep floor(N/D), N mod D and the constant per-line increment.

    D is positive and the remainder is always in [0,D). Initial setup may use
    division. Every following scanline uses additions and one comparison.
    """

    quotient: int
    remainder: int
    denominator: int
    step_quotient: int
    step_remainder: int

    @classmethod
    def from_edge(cls, x0, y0, x1, y1, line):
        a = y0 - y1
        b = x1 - x0
        if not a:
            raise ValueError("horizontal edges have no x intersection")
        inclusive = y1 < y0 or (y1 == y0 and x1 > x0)
        constant = x0 * y1 - x1 * y0 - (not inclusive)
        d = b * (line * 16 + 8) + constant + a * 8
        # Same numerator and positive denominator as renderer.sv.
        n = -d if a > 0 else d
        denominator = abs(a) * 16
        delta = (-b if a > 0 else b) * 16
        quotient, remainder = divmod(n, denominator)
        step_quotient, step_remainder = divmod(delta, denominator)
        return cls(
            quotient, remainder, denominator, step_quotient, step_remainder
        )

    def advance(self):
        self.quotient += self.step_quotient
        self.remainder += self.step_remainder
        if self.remainder >= self.denominator:
            self.remainder -= self.denominator
            self.quotient += 1

    def bound(self, positive_edge):
        # Left edges round upwards, right edges downwards.
        return self.quotient + (positive_edge and self.remainder != 0)
