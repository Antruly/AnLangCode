#ifndef ANLANG_STATUS_H
#define ANLANG_STATUS_H

typedef enum uv_status {
  UV_OK = 0,
  UV_ERR_INVALID_ARGUMENT,
  UV_ERR_OOM,
  UV_ERR_IO,
  UV_ERR_FORMAT,
  UV_ERR_CHECK,
  UV_ERR_NOT_IMPLEMENTED,
  UV_ERR_INTERNAL
} uv_status;

const char *uv_status_name(uv_status status);

#endif
