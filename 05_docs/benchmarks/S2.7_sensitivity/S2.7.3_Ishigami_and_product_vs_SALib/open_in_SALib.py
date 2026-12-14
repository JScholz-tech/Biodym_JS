"""Sobol indices of the Ishigami function with SALib (as in SI2, Test S2.7.3).

Run:  uv run --no-project --with SALib --with matplotlib python open_in_SALib.py
"""
import matplotlib.pyplot as plt
from SALib.analyze import sobol
from SALib.sample import sobol as sobol_sample
from SALib.test_functions import Ishigami

problem = {"num_vars": 3, "names": ["x1", "x2", "x3"], "bounds": [[-3.14159265359, 3.14159265359]] * 3}
X = sobol_sample.sample(problem, 2 ** 14, calc_second_order=False, seed=11)
Si = sobol.analyze(problem, Ishigami.evaluate(X), calc_second_order=False, seed=11, print_to_console=True)
Si.plot()  # bars of S1 and ST with confidence intervals; exact: S1 = 0.314, 0.442, 0; ST = 0.558, 0.442, 0.244
plt.tight_layout()
plt.show()
