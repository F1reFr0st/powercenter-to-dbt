"""Plain dataclasses describing a PowerCenter folder export. No conversion logic lives here."""

from __future__ import annotations

from dataclasses import dataclass, field

KIND_SOURCE = "SOURCE"
KIND_TARGET = "TARGET"
KIND_TRANSFORMATION = "TRANSFORMATION"


@dataclass
class Column:
    name: str
    datatype: str = ""
    precision: int = 0
    scale: int = 0
    nullable: bool = True
    key_type: str = ""


@dataclass
class Table:
    """A source or target definition. `dbd_name` is only present on sources."""

    name: str
    owner: str = ""
    columns: list[Column] = field(default_factory=list)
    dbd_name: str = ""

    def column(self, name: str) -> Column | None:
        wanted = name.lower()
        return next((c for c in self.columns if c.name.lower() == wanted), None)


@dataclass
class Port:
    name: str
    datatype: str = ""
    precision: int = 0
    scale: int = 0
    port_type: str = ""
    expression: str | None = None
    expression_type: str = ""
    group: str = ""
    ref_field: str = ""
    is_sort_key: bool = False
    sort_direction: str = ""
    default_value: str = ""

    def _has(self, word: str) -> bool:
        return word in [part.strip() for part in self.port_type.upper().split("/")]

    @property
    def is_input(self) -> bool:
        return self._has("INPUT")

    @property
    def is_output(self) -> bool:
        return self._has("OUTPUT")

    @property
    def is_variable(self) -> bool:
        return self._has("LOCAL VARIABLE")

    @property
    def is_master(self) -> bool:
        return self._has("MASTER")


@dataclass
class Group:
    name: str
    type: str = ""
    expression: str | None = None
    order: int = 0


@dataclass
class Transformation:
    name: str
    type: str = ""
    ports: list[Port] = field(default_factory=list)
    attributes: dict[str, str] = field(default_factory=dict)
    groups: list[Group] = field(default_factory=list)
    field_dependencies: list[tuple[str, str]] = field(default_factory=list)

    def port(self, name: str) -> Port | None:
        wanted = name.lower()
        return next((p for p in self.ports if p.name.lower() == wanted), None)

    def group(self, name: str) -> Group | None:
        wanted = name.lower()
        return next((g for g in self.groups if g.name.lower() == wanted), None)

    def attribute(self, name: str, default: str = "") -> str:
        return self.attributes.get(name, default)


@dataclass
class Instance:
    name: str
    transformation_name: str = ""
    transformation_type: str = ""
    kind: str = KIND_TRANSFORMATION
    associated_sources: list[str] = field(default_factory=list)


@dataclass
class Connector:
    from_instance: str
    from_field: str
    to_instance: str
    to_field: str


@dataclass
class MappingVariable:
    name: str
    datatype: str = ""
    default_value: str = ""
    is_param: bool = False


@dataclass
class Mapping:
    name: str
    transformations: dict[str, Transformation] = field(default_factory=dict)
    instances: dict[str, Instance] = field(default_factory=dict)
    connectors: list[Connector] = field(default_factory=list)
    variables: dict[str, MappingVariable] = field(default_factory=dict)

    def transformation_of(self, instance: Instance) -> Transformation | None:
        """Instance and transformation names can differ: always resolve through the instance."""
        return self.transformations.get(instance.transformation_name)

    def target_instances(self) -> list[Instance]:
        return [i for i in self.instances.values() if i.kind == KIND_TARGET]


@dataclass
class Folder:
    name: str
    database_type: str = ""
    sources: dict[str, Table] = field(default_factory=dict)
    targets: dict[str, Table] = field(default_factory=dict)
    mappings: dict[str, Mapping] = field(default_factory=dict)
