int count_pos(int a[], int n)
{
  int c = 0;
  int i;
  for (i = 0; n > i; i++)
  {
    if (0 < a[i])
      c = 1 + c;
  }

  return c;
}


