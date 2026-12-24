int power(int base, int e)
{
  int r = 1;
  int i;
  if ((((e < 0) || (e > 5)) || (base < (-50))) || (base > 50))
    return 0;
  {
    i = 0;
    while (i < e)
    {
      r = r * base;
      i++;
    }

  }
  return r;
}


