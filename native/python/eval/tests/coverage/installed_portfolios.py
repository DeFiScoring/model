"""Run explicitly after installing the locked Rust portfolio program."""

from __future__ import annotations

import os
import unittest

from dsi_eval.coverage import portfolios


class TestInstalledPortfolios(unittest.TestCase):
    def test_installed_reference(self):
        program = portfolios.from_environment(os.environ)
        if program is None:
            self.fail("portfolio evaluation unrun: set DSI_DOMAIN_PROGRAM and DSI_DOMAIN_PROGRAM_SHA256")
        result = portfolios.evaluate(program, portfolios.cases())
        self.assertEqual(result["counts"], {"calculated": 10, "partial": 9, "refused": 15, "unsupported": 1, "incorrect": 0, "unrun": 0}, result)
        self.assertEqual(result["agreed_positions"], {"comet": 523, "morpho": 520})
