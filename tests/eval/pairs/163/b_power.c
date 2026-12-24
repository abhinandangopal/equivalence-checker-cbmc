int power(int base, int e)
{
  int r = 1;
  int i;
  if ((((0 > e) || (5 < e)) || ((-50) > base)) || (50 < base))
    return 0;
  for (i = 0; e > i; i++)
    r = base * r;

  return r;
}


