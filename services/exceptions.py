from rest_framework.views import exception_handler
from rest_framework.response import Response


def custom_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return response

    if response.status_code == 400 and isinstance(response.data, dict):
        field_errors = {}
        message_parts = []
        for key, value in response.data.items():
            if isinstance(value, list):
                field_errors[key] = [str(v) for v in value]
                message_parts.extend(str(v) for v in value)
            elif isinstance(value, dict):
                for k2, v2 in value.items():
                    if isinstance(v2, list):
                        field_errors[k2] = [str(v) for v in v2]
                        message_parts.extend(str(v) for v in v2)

        response.data = {
            "error": {
                "code": "VALIDATION_ERROR",
                "message": "; ".join(message_parts) if message_parts else "Validation failed.",
                "field_errors": field_errors,
            }
        }

    return response

