int gcd(int v0_a, int v1_b)
{
  if (!(0 > v0_a))
  {
  }
  else
    v0_a = -v0_a;
  if (!(0 > v1_b))
  {
  }
  else
    v1_b = -v1_b;
  while (0 != v1_b)
  {
    int v2_t = v0_a % v1_b;
    v0_a = v1_b;
    v1_b = v2_t;
  }

  return v0_a;
}


