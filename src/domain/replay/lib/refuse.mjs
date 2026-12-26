// A refusal that does not repeat its input. The message is only a code, because
// messages end up in logs and an identifier can hold something private. The
// name that was refused is in `detail`, for the caller that sent it.
export const refusal = (Kind, code, detail) => Object.assign(new Kind(code), { code, detail });
