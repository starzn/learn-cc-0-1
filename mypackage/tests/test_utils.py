"""Tests for mypackage.utils."""

import unittest

from mypackage.utils import add, subtract, greet, is_palindrome


class TestAdd(unittest.TestCase):
    def test_positive_numbers(self):
        self.assertEqual(add(2, 3), 5)

    def test_negative_numbers(self):
        self.assertEqual(add(-1, -2), -3)

    def test_mixed_numbers(self):
        self.assertEqual(add(-1, 5), 4)

    def test_floats(self):
        self.assertAlmostEqual(add(0.1, 0.2), 0.3, places=7)


class TestSubtract(unittest.TestCase):
    def test_positive_numbers(self):
        self.assertEqual(subtract(5, 3), 2)

    def test_negative_result(self):
        self.assertEqual(subtract(3, 5), -2)

    def test_zero(self):
        self.assertEqual(subtract(0, 0), 0)


class TestGreet(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(greet("World"), "Hello, World!")

    def test_empty_string(self):
        self.assertEqual(greet(""), "Hello, !")


class TestIsPalindrome(unittest.TestCase):
    def test_simple_palindrome(self):
        self.assertTrue(is_palindrome("racecar"))

    def test_not_palindrome(self):
        self.assertFalse(is_palindrome("hello"))

    def test_case_insensitive(self):
        self.assertTrue(is_palindrome("RaceCar"))

    def test_with_spaces(self):
        self.assertTrue(is_palindrome("nurses run"))

    def test_single_character(self):
        self.assertTrue(is_palindrome("a"))


if __name__ == "__main__":
    unittest.main()
