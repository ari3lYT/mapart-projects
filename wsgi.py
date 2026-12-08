from werkzeug.middleware.dispatcher import DispatcherMiddleware
from werkzeug.utils import redirect

from app import app


def landing(environ, start_response):
    return redirect("/mapart/")(environ, start_response)


application = DispatcherMiddleware(landing, {"/mapart": app})
