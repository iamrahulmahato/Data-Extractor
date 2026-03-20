from utils import describe_exception


class BlankError(Exception):
    pass


class MultiLineError(Exception):
    def __str__(self) -> str:
        return "first line\nsecond line"


def test_describe_exception_uses_class_name_for_blank_errors() -> None:
    assert describe_exception(BlankError()) == "BlankError"


def test_describe_exception_flattens_message_text() -> None:
    assert describe_exception(MultiLineError()) == "MultiLineError: first line second line"
