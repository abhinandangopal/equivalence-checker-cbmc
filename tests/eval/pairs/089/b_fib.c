int fib(int v3_n)
{
  int v0_a = 0;
  int v1_b = 1;
  int v2_i;
  if (!((0 > v3_n) || (40 < v3_n)))
  {
  }
  else
    return -1;
  {
    v2_i = 0;
    while (v3_n > v2_i)
    {
      int v4_t = v1_b + v0_a;
      v0_a = v1_b;
      v1_b = v4_t;
      v2_i++;
    }

  }
  return v0_a;
}


