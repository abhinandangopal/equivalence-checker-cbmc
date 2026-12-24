int gcd(int v0_a, int v1_b)
{
  if (v0_a < 0)
    v0_a = -v0_a;
  if (v1_b < 0)
    v1_b = -v1_b;
  while (v1_b != 0)
  {
    int v2_t = v0_a % v1_b;
    v0_a = v1_b;
    v1_b = v2_t;
  }

  return v0_a;
}


