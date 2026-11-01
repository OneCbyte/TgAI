from flask import Flask

app = Flask(__name__)


@app.route("/")
def home():
  return "<h1>Привет, мир! Это моё первое Flask-приложение.</h1>"


@app.route("/hello/<name>")
def hello_user(name):
  return f"<h1>Привет, {name}!</h1>"


if __name__ == "__main__":
  app.run(debug=True)