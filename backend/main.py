from fastapi import FastAPI

app = FastAPI(title="QueryDesk")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
