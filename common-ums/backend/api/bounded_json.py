from io import BytesIO

from rest_framework.exceptions import APIException
from rest_framework.parsers import JSONParser


class RequestTooLarge(APIException):
    status_code = 413
    default_detail = "JSON request exceeds the supported size."
    default_code = "request_too_large"


class BoundedJSONParser(JSONParser):
    max_bytes = 512 * 1024

    def parse(self, stream, media_type=None, parser_context=None):
        data = stream.read(self.max_bytes + 1)
        if len(data) > self.max_bytes:
            raise RequestTooLarge
        return super().parse(BytesIO(data), media_type, parser_context)
