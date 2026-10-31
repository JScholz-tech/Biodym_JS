# Contributing to BioDYM

Thank you for your interest in contributing to BioDYM! We welcome contributions from the community.

## How to Contribute

### Reporting Bugs

If you find a bug, please open an issue on [GitHub Issues](https://github.com/JScholz-tech/Biodym_JS/issues) with:
- A clear, descriptive title
- Steps to reproduce the issue
- Expected vs actual behavior
- Your environment (OS, Python version, BioDYM version)
- Minimal example code if applicable

### Suggesting Enhancements

Enhancement suggestions are tracked as GitHub issues. When creating an enhancement suggestion, please include:
- A clear description of the proposed feature
- Rationale for why this enhancement would be useful
- Possible implementation approach (if you have ideas)

### Pull Requests

1. **Fork the repository** and create your branch from `main`
2. **Make your changes**:
   - Follow the existing code style (PEP 8; Ruff recommended for new code)
   - Add NumPy-style docstrings to all new functions
   - Update documentation if needed
3. **Add tests** for any new functionality
4. **Run the test suite**: `uv run pytest`
5. **Run code quality checks** on the files you changed: `uvx ruff format <files> && uvx ruff check <files>`
6. **Commit your changes** with a clear commit message
7. **Push to your fork** and submit a pull request

### Commit Message Guidelines

Use clear, descriptive commit messages:
```
type(scope): brief description

Longer description if needed.

Fixes #issue_number
```

Types: `feat`, `fix`, `docs`, `test`, `refactor`, `chore`

### Code Style

- **Python**: Follow PEP 8. Ruff is recommended for new and changed code; the existing code base is not yet Ruff-clean and CI does not run it
- **Docstrings**: NumPy-style for all public functions
- **Type hints**: Use where appropriate
- **Comments**: Explain "why", not "what"

### Testing

- All new code should include tests
- Run `uv run pytest` before submitting
- Aim for >80% code coverage
- Test both happy paths and edge cases

### New process logics

A new process logic (PL) counts as verified only when it has all three of:

- **Tutorial with reference results**: a tutorial study in `01_data/01_input/case_studies/` registered in the SystemDefiner, which shows the PL in the smallest system that uses it
- **Golden regression test**: the tutorial's results stored under `04_tests/golden/` (`uv run python 04_tests/golden/generate_references.py`) and checked by `04_tests/test_golden_regression.py`
- **Benchmark**: a comparison with an analytical solution or another tool (ODYM, flodym, STAN) under `04_tests/benchmarks/`

The PL must also converge within the solver's fixed-point iteration for the systems it is meant for; state in the tutorial if a configuration can prevent convergence.

### Documentation

- Update README.md if adding user-facing features
- Add docstrings to all new functions
- Update the docs under `05_docs/` for new features (see [05_docs/README.md](05_docs/README.md))
- Keep CHANGELOG.md updated
- If you add a runtime dependency in `pyproject.toml`, mirror it in
  `environment.yml` so conda users stay at parity

## Development Setup

```bash
# Clone your fork
git clone https://github.com/YOUR_USERNAME/Biodym_JS.git
cd Biodym_JS

# Install dependencies
uv sync

# Run tests
uv run pytest

# Run code quality checks on the files you changed (ruff is not a project
# dependency; uvx fetches it on demand)
uvx ruff format <files>
uvx ruff check <files>
```

## Project layout & how it runs

Top-level folders are number-prefixed (`01_data`, `02_src`, … `06_framework`) to
suggest a workflow order. A digit-prefixed folder cannot itself be a Python import
package, so `uv sync` installs the packages *inside* `02_src/` in editable mode, and
the workflow notebook and `04_tests/conftest.py` additionally put `02_src/` and
`06_framework/` on `sys.path` at runtime — so always run BioDYM and the tests
**from the repository root**.

## Getting Help

- Browse the docs index: [05_docs/README.md](05_docs/README.md)
- Work through the tutorials and the Glossary in the SystemDefiner (`uv run biodym`)
- Ask questions in [GitHub Discussions](https://github.com/JScholz-tech/Biodym_JS/discussions)

## License

By contributing, you agree that your contributions will be licensed under the MIT License.

## Questions?

Feel free to open an issue or start a discussion if you have questions!

---

Thank you for contributing to BioDYM! 🌱
