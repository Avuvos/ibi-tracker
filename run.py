"""Start the local IBI dashboard server."""

import uvicorn


def main() -> None:
    """Start the local dashboard server."""
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=False)


if __name__ == "__main__":
    main()
