int count_pos(int a[], int n)
{
  int c = 0;
  int i;
  for (i = 0; i < n; i++)
  {
    if (a[i] > 1)
      c = c + 1;
  }

  return c;
}


