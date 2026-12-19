#include "anlangc/status.h"

const char *uv_status_name(uv_status status) {
  switch (status) {
    case UV_OK:
      return "OK";
    case UV_ERR_INVALID_ARGUMENT:
      return "INVALID_ARGUMENT";
    case UV_ERR_OOM:
      return "OUT_OF_MEMORY";
    case UV_ERR_IO:
      return "IO";
    case UV_ERR_FORMAT:
      return "FORMAT";
    case UV_ERR_CHECK:
      return "CHECK";
    case UV_ERR_NOT_IMPLEMENTED:
      return "NOT_IMPLEMENTED";
    case UV_ERR_INTERNAL:
      return "INTERNAL";
  }
  return "UNKNOWN";
}
