from enum import IntEnum


class RecordedEventV1SchemaVersionType0(IntEnum):
    VALUE_1 = 1

    def __str__(self) -> str:
        return str(self.value)
