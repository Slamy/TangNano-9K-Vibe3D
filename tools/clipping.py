"""Polygon clipping shared by the host-side demos and geometry tools."""


def clip_polygon(points, distance):
    """Clip a nonempty polygon to distance >= 0, interpolating all components."""
    result = []
    previous = points[-1]
    dp = distance(previous)
    for point in points:
        d = distance(point)
        if (dp >= 0) != (d >= 0):
            t = dp / (dp - d)
            result.append(
                tuple(a + t * (b - a) for a, b in zip(previous, point))
            )
        if d >= 0:
            result.append(point)
        previous, dp = point, d
    return result
