int count_pos(int a[], int n)
{
  int c = 0;
  int i;
  for (i = 1; i < n; i++)
  {
    if (a[i] > 0)
      c = c + 1;
  }

  return c;
}


