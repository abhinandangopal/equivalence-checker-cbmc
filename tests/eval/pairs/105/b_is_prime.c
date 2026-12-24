int is_prime(int v1_n)
{
  int v0_d;
  if (v1_n < 2)
    return 0;
  for (v0_d = 2; (v0_d * v0_d) <= v1_n; v0_d++)
  {
    if ((v1_n % v0_d) == 0)
      return 0;
  }

  return 1;
}


