"""Start the API:  python run.py   (then open http://localhost:8000/docs)"""
import uvicorn

if __name__ == "__main__":
    uvicorn.run("backend.app.main:app", host="0.0.0.0", port=8000, reload=False)
