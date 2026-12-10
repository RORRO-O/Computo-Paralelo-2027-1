# RAM Electronics · prospección y atención automatizada (FastAPI)
# make            crea .venv e instala dependencias (solo la primera vez o si cambian los requirements)
# make test       pruebas unitarias (sin llamadas a APIs reales)
# make run        servidor en http://127.0.0.1:8000 (landing, /health y webhook de WhatsApp)
# make demo       conversación de ejemplo en consola sin API de Anthropic
# make chat       conversación interactiva en consola (usa Claude si hay ANTHROPIC_API_KEY)
# make guiones    5 guiones de 40 s + payloads de HeyGen en modo dry-run
# make kb         valida la base de conocimiento y lista los [COMPLETAR_...] pendientes
# make faqs       regenera data/faqs.md desde la base de conocimiento
# make leads      lista los leads guardados en data/leads.db
# make clean      borra cachés (conserva .venv, data/ y output/) · make distclean también borra .venv

PY      ?= python3
VENV    := .venv
BIN     := $(VENV)/bin
STAMP   := $(VENV)/.instalado
HOST    ?= 127.0.0.1
PORT    ?= 8000
PIP_OPTS := --quiet --disable-pip-version-check --root-user-action=ignore

.PHONY: all run test demo chat guiones kb faqs leads clean distclean

all: $(STAMP)

$(STAMP): requirements.txt requirements-dev.txt
	$(PY) -m venv $(VENV)
	$(BIN)/python -m pip install $(PIP_OPTS) -r requirements-dev.txt
	touch $(STAMP)

run: $(STAMP)
	$(BIN)/python -m uvicorn app.main:create_app --factory --host $(HOST) --port $(PORT)

test: $(STAMP)
	$(BIN)/python -m pytest

demo: $(STAMP)
	$(BIN)/python scripts/test_chat_cli.py --offline --demo

chat: $(STAMP)
	$(BIN)/python scripts/test_chat_cli.py

guiones: $(STAMP)
	$(BIN)/python -m app.agents.script_generator --heygen

kb: $(STAMP)
	$(BIN)/python -m app.knowledge --verificar

faqs: $(STAMP)
	$(BIN)/python -m app.knowledge --exportar-faqs

leads: $(STAMP)
	$(BIN)/python scripts/ver_leads.py

clean:
	find . -path ./$(VENV) -prune -o -name __pycache__ -type d -prune -exec $(RM) -r {} +
	$(RM) -r .pytest_cache

distclean: clean
	$(RM) -r $(VENV)
