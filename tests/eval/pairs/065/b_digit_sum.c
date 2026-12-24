int digit_sum(int v0_n)
{
  int v1_s = 0;
  if (v0_n < 0)
    v0_n = -v0_n;
  while (v0_n > 0)
  {
    v1_s = v1_s + (v0_n % 10);
    v0_n = v0_n / 10;
  }

  return v1_s;
}


