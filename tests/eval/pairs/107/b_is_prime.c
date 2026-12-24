int is_prime(int n)
{
  int d;
  if (2 > n)
    return 0;
  for (d = 2; n >= (d * d); d++)
  {
    if (0 == (n % d))
      return 0;
  }

  return 1;
}


