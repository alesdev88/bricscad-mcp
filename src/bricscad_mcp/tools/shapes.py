"""What the draw and edit tools accept. Angles are degrees here and radians on the wire."""

import math
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Number = Annotated[float, Field(allow_inf_nan=False)]
Positive = Annotated[float, Field(allow_inf_nan=False, gt=0)]
Point = Annotated[list[Number], Field(min_length=2, max_length=3)]


def point3(point: list[float]) -> list[float]:
    x, y, *z = point
    return [float(x), float(y), float(z[0]) if z else 0.0]


def line_breaks(text: str) -> str:
    """MTEXT marks a line break with the code \\P."""
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\P")


def has_line_break(text: str) -> bool:
    return "\n" in text or "\r" in text


def one_line_values(values: dict[str, str]) -> dict[str, str]:
    """An attribute holds one line, and a raw line break would go in unconverted."""
    for tag, value in values.items():
        if has_line_break(value):
            raise ValueError(f"attribute {tag} holds one line")
    return values


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Rotate(Strict):
    angle: Number
    base: Point


class Scale(Strict):
    factor: Positive
    base: Point


class AttributeUpdate(Strict):
    handle: str
    values: Annotated[dict[str, str], Field(min_length=1)]

    _one_line = field_validator("values")(one_line_values)


Point2D = Annotated[list[Number], Field(min_length=2, max_length=2)]


class Shape(Strict):
    layer: str = "0"


class Line(Shape):
    type: Literal["line"]
    start: Point
    end: Point

    def to_wire(self) -> list[Any]:
        return [self.type, self.layer, point3(self.start), point3(self.end)]


class Polyline(Shape):
    type: Literal["polyline"]
    vertices: Annotated[list[Point2D], Field(min_length=2)]
    bulges: list[Number] | None = None
    closed: bool = False
    elevation: Number = 0.0

    @model_validator(mode="after")
    def bulges_match_vertices(self) -> "Polyline":
        if self.bulges is not None and len(self.bulges) != len(self.vertices):
            raise ValueError("bulges needs one value per vertex")
        return self

    def to_wire(self) -> list[Any]:
        vertices = [[float(x), float(y)] for x, y in self.vertices]
        bulges = None if self.bulges is None else [float(bulge) for bulge in self.bulges]
        return [self.type, self.layer, vertices, bulges, self.closed, float(self.elevation)]


class Circle(Shape):
    type: Literal["circle"]
    center: Point
    radius: Positive

    def to_wire(self) -> list[Any]:
        return [self.type, self.layer, point3(self.center), float(self.radius)]


class Arc(Shape):
    type: Literal["arc"]
    center: Point
    radius: Positive
    start_angle: Number
    end_angle: Number

    def to_wire(self) -> list[Any]:
        return [
            self.type, self.layer, point3(self.center), float(self.radius),
            math.radians(self.start_angle), math.radians(self.end_angle),
        ]


class Text(Shape):
    type: Literal["text"]
    position: Point
    text: str
    height: Positive
    rotation: Number = 0.0
    style: str | None = None

    @field_validator("text")
    @classmethod
    def one_line(cls, value: str) -> str:
        if has_line_break(value):
            raise ValueError("text holds one line, use mtext for line breaks")
        return value

    def to_wire(self) -> list[Any]:
        return [
            self.type, self.layer, point3(self.position), self.text, float(self.height),
            math.radians(self.rotation), self.style,
        ]


class MText(Shape):
    type: Literal["mtext"]
    position: Point
    text: str
    height: Positive
    width: Annotated[Number, Field(ge=0)] = 0.0
    style: str | None = None

    def to_wire(self) -> list[Any]:
        return [
            self.type, self.layer, point3(self.position), line_breaks(self.text), float(self.height),
            float(self.width), self.style,
        ]


class Dimension(Shape):
    type: Literal["dimension"]
    kind: Literal["linear", "aligned"] = "linear"
    start: Point
    end: Point
    line_point: Point
    rotation: Number = 0.0

    def to_wire(self) -> list[Any]:
        return [
            self.type, self.layer, self.kind, point3(self.start), point3(self.end), point3(self.line_point),
            math.radians(self.rotation),
        ]


class Hatch(Shape):
    type: Literal["hatch"]
    points: Annotated[list[Point2D], Field(min_length=3)]
    pattern: str = "SOLID"
    scale: Positive = 1.0
    angle: Number = 0.0

    def to_wire(self) -> list[Any]:
        points = [[float(x), float(y)] for x, y in self.points]
        return [self.type, self.layer, points, self.pattern, float(self.scale), math.radians(self.angle)]


class Insert(Shape):
    type: Literal["insert"]
    block: str
    position: Point
    scale: Positive = 1.0
    rotation: Number = 0.0
    attributes: dict[str, str] = Field(default_factory=dict)

    _one_line = field_validator("attributes")(one_line_values)

    @field_validator("block")
    @classmethod
    def named_block(cls, value: str) -> str:
        if not value or value.startswith("*"):
            raise ValueError("give the name of a block defined in the drawing")
        return value

    def to_wire(self) -> list[Any]:
        return [
            self.type, self.layer, self.block, point3(self.position), float(self.scale),
            math.radians(self.rotation), [[tag, value] for tag, value in self.attributes.items()],
        ]


class Ellipse(Shape):
    type: Literal["ellipse"]
    center: Point
    major_radius: Positive
    minor_radius: Positive
    rotation: Number = 0.0
    start_angle: Number = 0.0
    end_angle: Number = 360.0

    def to_wire(self) -> list[Any]:
        """BricsCAD stores the major axis as a vector and the minor radius as a ratio of it.

        Angles are parameters: degrees on the circle the ellipse is squashed from.
        """
        rotation, start, end = self.rotation, self.start_angle, self.end_angle
        major, minor = self.major_radius, self.minor_radius
        if minor > major:
            major, minor = minor, major
            rotation, start, end = rotation + 90, start - 90, end - 90
        turn = math.radians(rotation)
        axis = [major * math.cos(turn), major * math.sin(turn), 0.0]
        sweep = (end - start) % 360 or 360
        start_parameter = math.radians(start % 360)
        return [
            self.type, self.layer, point3(self.center), axis, minor / major,
            start_parameter, start_parameter + math.radians(sweep),
        ]


class Spline(Shape):
    type: Literal["spline"]
    fit_points: Annotated[list[Point], Field(min_length=3)]

    def to_wire(self) -> list[Any]:
        return [self.type, self.layer, [value for point in self.fit_points for value in point3(point)]]


class DrawingPoint(Shape):
    type: Literal["point"]
    position: Point

    def to_wire(self) -> list[Any]:
        return [self.type, self.layer, point3(self.position)]


class Multileader(Shape):
    type: Literal["multileader"]
    points: Annotated[list[Point], Field(min_length=2)]
    text: str

    def to_wire(self) -> list[Any]:
        flat = [value for point in self.points for value in point3(point)]
        return [self.type, self.layer, flat, line_breaks(self.text)]


class AngularDimension(Shape):
    type: Literal["angular_dimension"]
    center: Point
    start: Point
    end: Point
    line_point: Point

    def to_wire(self) -> list[Any]:
        return [
            "angular-dimension", self.layer, point3(self.center), point3(self.start), point3(self.end),
            point3(self.line_point),
        ]


class RadialDimension(Shape):
    type: Literal["radial_dimension", "diameter_dimension"]
    center: Point
    chord_point: Point
    leader_length: Annotated[Number, Field(ge=0)] = 0.0

    def to_wire(self) -> list[Any]:
        center, chord = point3(self.center), point3(self.chord_point)
        if center[:2] == chord[:2]:
            raise ValueError("chord_point must lie on the circle, away from its center")
        if self.type == "radial_dimension":
            return ["radial-dimension", self.layer, center, chord, float(self.leader_length)]
        far = [2 * c - p for c, p in zip(center, chord)]
        return ["diameter-dimension", self.layer, chord, far, float(self.leader_length)]


class Table(Shape):
    type: Literal["table"]
    position: Point
    cells: Annotated[list[Annotated[list[str], Field(min_length=1)]], Field(min_length=1)]
    row_height: Positive
    column_width: Positive
    text_height: Positive | None = None

    def to_wire(self) -> list[Any]:
        columns = max(len(row) for row in self.cells)
        rows = [row + [""] * (columns - len(row)) for row in self.cells]
        return [
            self.type, self.layer, point3(self.position), len(rows), columns, float(self.row_height),
            float(self.column_width), [[line_breaks(cell) for cell in row] for row in rows],
            None if self.text_height is None else float(self.text_height),
        ]


class Wipeout(Shape):
    type: Literal["wipeout"]
    points: Annotated[list[Point2D], Field(min_length=3)]

    def to_wire(self) -> list[Any]:
        return [self.type, self.layer, [[float(x), float(y)] for x, y in self.points]]


def signed_area(points: list[list[float]]) -> float:
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1])) / 2


# An arc that bulges 110 degrees, as revision clouds are usually drawn.
CLOUD_BULGE = math.tan(math.radians(110) / 4)


class RevisionCloud(Shape):
    type: Literal["revision_cloud"]
    points: Annotated[list[Point2D], Field(min_length=3)]
    arc_length: Positive

    def to_wire(self) -> list[Any]:
        """A revision cloud is a closed polyline of arcs that bulge outwards."""
        corners = [[float(x), float(y)] for x, y in self.points]
        area = signed_area(corners)
        if area == 0:
            raise ValueError("the points of a revision cloud must enclose an area")
        # A positive bulge curves to the right of the direction of travel, outside an anticlockwise outline.
        bulge = CLOUD_BULGE if area > 0 else -CLOUD_BULGE
        vertices = []
        for (x1, y1), (x2, y2) in zip(corners, corners[1:] + corners[:1]):
            steps = max(1, round(math.hypot(x2 - x1, y2 - y1) / self.arc_length))
            vertices += [[x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps] for i in range(steps)]
        if len(vertices) > 4000:
            raise ValueError("arc_length is too short for this cloud: it would need over 4000 arcs")
        return ["polyline", self.layer, vertices, [bulge] * len(vertices), True, 0.0]


Entity = Annotated[
    Line | Polyline | Circle | Arc | Text | MText | Dimension | Hatch | Insert | Ellipse | Spline | DrawingPoint
    | Multileader | AngularDimension | RadialDimension | Table | Wipeout | RevisionCloud,
    Field(discriminator="type"),
]
