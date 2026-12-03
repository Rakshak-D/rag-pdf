# Python environments

Use `rag-env` as the normal project interpreter, or invoke the interpreter of your own virtual environment explicitly. Install `requirements.txt` for the application and `requirements-dev.txt` for its tests and tooling. The application uses Starlette and Uvicorn. FastAPI is not a dependency.

| Workload | Dependency source |
| --- | --- |
| Local product and Ollama client | `requirements.txt` |
| Product tests, Ruff and dependency audits | `requirements-dev.txt` |
| Optional BGE and OpenCLIP subprocess | A research interpreter with the matching model libraries and already cached weights |
| Historical research notebooks and Chroma jobs | `requirements-research.txt` and the relevant historical lock or freeze |

For a notebook, choose the research interpreter in your editor before executing any cells. The tracked notebooks use portable kernel metadata. Preserve their recorded settings and outputs. Windows users running the project locally can select `rag-env/Scripts/python.exe` when it has the research libraries installed.

The CUDA freeze and the CPU research lock describe different environments. Keep their pins intact for reproduction. A mixed product and CUDA development environment can differ from both historical snapshots. Check it with `python -m pip check`, confirm the intended Torch build and CUDA availability, and run research checks independently of product tests.

For an experiment that specifically needs CPU-lock parity, recreate a separate Python 3.10 environment using the command in `requirements-research-lock.txt`. Run that environment by its own interpreter. CPU parity does not require keeping a second interpreter installed for ordinary work, and this setup should leave a working CUDA environment intact.

Set `RAG_PDF_RESEARCH_PYTHON` to an absolute path to the research interpreter if it is kept separately. The product launches the optional embedding adapters in a subprocess. Set this variable to `off` for a product-only run. The usual launch does not serve the Chroma research APIs. The optional `--research` switch enables them.
