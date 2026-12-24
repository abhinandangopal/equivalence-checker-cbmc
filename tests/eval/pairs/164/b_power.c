int power(int base, int e)
{
  int r = 1;
  int i;
  if (!((((e < 0) || (e > 5)) || (base < (-50))) || (base > 50)))
  {
  }
  else
    return 0;
  for (i = 0; i < e; i++)
    r = r * base;

  return r;
}


