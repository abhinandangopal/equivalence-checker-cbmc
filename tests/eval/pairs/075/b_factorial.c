int factorial(int v1_n)
{
  int v2_r = 1;
  int v0_i;
  if ((v1_n < 0) || (v1_n > 12))
    return -1;
  for (v0_i = 2; v0_i <= v1_n; v0_i++)
    v2_r = v2_r * v0_i;

  return v2_r;
}


