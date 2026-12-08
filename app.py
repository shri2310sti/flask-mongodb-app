from flask import Flask, request, jsonify
from pymongo import MongoClient
from datetime import datetime
import os

app = Flask(__name__)

# MongoDB connection settings come from environment variables
# (in Kubernetes they are injected from a Secret / Deployment spec).
MONGO_HOST = os.environ.get("MONGODB_HOST", "localhost")
MONGO_PORT = int(os.environ.get("MONGODB_PORT", "27017"))
MONGO_USER = os.environ.get("MONGODB_USERNAME")
MONGO_PASS = os.environ.get("MONGODB_PASSWORD")

if MONGO_USER and MONGO_PASS:
    # Authenticated connection (user is created in the 'admin' database)
    client = MongoClient(
        host=MONGO_HOST,
        port=MONGO_PORT,
        username=MONGO_USER,
        password=MONGO_PASS,
        authSource="admin",
        serverSelectionTimeoutMS=5000,
    )
else:
    # Fallback for local, unauthenticated development
    client = MongoClient(os.environ.get("MONGODB_URI", "mongodb://localhost:27017/"))

db = client.flask_db
collection = db.data


@app.route("/")
def index():
    return f"Welcome to the Flask app! The current time is: {datetime.now()}"


@app.route("/data", methods=["GET", "POST"])
def data():
    if request.method == "POST":
        payload = request.get_json()
        collection.insert_one(payload)
        return jsonify({"status": "Data inserted"}), 201

    # GET: return all documents without the internal _id field
    docs = list(collection.find({}, {"_id": 0}))
    return jsonify(docs), 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
